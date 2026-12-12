import hashlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import HTTPException, Request

from backend.core.cache import get_redis_client
from backend.core.config import settings

logger = logging.getLogger("backend.rate_limit")
_INCREMENT_WITH_TTL = """
local count = redis.call('INCR', KEYS[1])
local ttl = redis.call('TTL', KEYS[1])
if ttl < 0 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
    ttl = redis.call('TTL', KEYS[1])
end
return {count, ttl}
"""
_ACQUIRE_CONCURRENCY_LEASE = """
local now = redis.call('TIME')
local now_ms = tonumber(now[1]) * 1000 + math.floor(tonumber(now[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now_ms)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[1]) then
    return 0
end
local ttl_ms = tonumber(ARGV[2]) * 1000
redis.call('ZADD', KEYS[1], now_ms + ttl_ms, ARGV[3])
if redis.call('PTTL', KEYS[1]) < ttl_ms + 1000 then
    redis.call('PEXPIRE', KEYS[1], ttl_ms + 1000)
end
return 1
"""
_RELEASE_CONCURRENCY_LEASE = """
local removed = redis.call('ZREM', KEYS[1], ARGV[1])
if redis.call('ZCARD', KEYS[1]) == 0 then
    redis.call('DEL', KEYS[1])
end
return removed
"""
_RESERVE_AUDIO_QUOTA = """
if #KEYS == 3 and redis.call('EXISTS', KEYS[3]) == 1 then
    return 1
end
local user_limit = tonumber(ARGV[1])
local org_limit = tonumber(ARGV[2])
local amount = tonumber(ARGV[3])
local window = tonumber(ARGV[4])
local user_enabled = tonumber(ARGV[5])
local org_enabled = tonumber(ARGV[6])
local user_used = 0
local org_used = 0
if user_enabled == 1 and user_limit > 0 then
    user_used = tonumber(redis.call('GET', KEYS[1]) or '0')
end
if org_enabled == 1 and org_limit > 0 then
    org_used = tonumber(redis.call('GET', KEYS[2]) or '0')
end
if (user_enabled == 1 and user_limit > 0 and user_used + amount > user_limit)
   or (org_enabled == 1 and org_limit > 0 and org_used + amount > org_limit) then
    return 0
end
if user_enabled == 1 and user_limit > 0 then
    redis.call('INCRBY', KEYS[1], amount)
    if redis.call('TTL', KEYS[1]) < 0 then
        redis.call('EXPIRE', KEYS[1], window)
    end
end
if org_enabled == 1 and org_limit > 0 then
    redis.call('INCRBY', KEYS[2], amount)
    if redis.call('TTL', KEYS[2]) < 0 then
        redis.call('EXPIRE', KEYS[2], window)
    end
end
if #KEYS == 3 then
    redis.call('SET', KEYS[3], '1', 'EX', window)
end
return 1
"""
_UNUSED_KEY = "rate_limit:unused"


async def _increment_with_ttl(key: str, window_seconds: int) -> tuple[int, int]:
    if not key or window_seconds <= 0:
        raise ValueError("rate limit key and positive window are required")
    count, ttl = await get_redis_client().eval(_INCREMENT_WITH_TTL, 1, key, window_seconds)
    return int(count), max(1, int(ttl))


def _service_unavailable() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail="Rate limiting is temporarily unavailable",
        headers={"Retry-After": "5"},
    )


def _build_rate_limit_exception(ttl: int) -> HTTPException:
    ttl = max(1, ttl)
    return HTTPException(
        status_code=429,
        detail=f"Too many attempts. Try again in {ttl} seconds.",
        headers={"Retry-After": str(ttl)},
    )


async def check_rate_limit(key: str, max_attempts: int, window_seconds: int) -> None:
    if max_attempts <= 0:
        raise ValueError("max_attempts must be positive")
    if window_seconds <= 0 or not key:
        raise ValueError("rate limit key and positive window are required")
    try:
        count, ttl = await _increment_with_ttl(key, window_seconds)
        if count > max_attempts:
            raise _build_rate_limit_exception(ttl)
    except HTTPException:
        raise
    except Exception:
        if not settings.RATE_LIMIT_FAIL_OPEN:
            raise _service_unavailable() from None
        logger.warning("rate limit check skipped (redis unavailable)")


async def enforce_rate_limit(key: str, max_attempts: int) -> None:
    if max_attempts <= 0:
        raise ValueError("max_attempts must be positive")
    try:
        count = await get_redis_client().get(key)
        if count is not None and int(count) > max_attempts:
            ttl = await get_redis_client().ttl(key)
            raise _build_rate_limit_exception(max(1, int(ttl)))
    except HTTPException:
        raise
    except Exception:
        if not settings.RATE_LIMIT_FAIL_OPEN:
            raise _service_unavailable() from None
        logger.warning("rate limit enforce skipped (redis unavailable)")


async def increment_rate_limit(key: str, window_seconds: int) -> int:
    if window_seconds <= 0 or not key:
        raise ValueError("rate limit key and positive window are required")
    try:
        count, _ = await _increment_with_ttl(key, window_seconds)
        return count
    except Exception:
        if not settings.RATE_LIMIT_FAIL_OPEN:
            raise _service_unavailable() from None
        logger.warning("rate limit increment skipped (redis unavailable)")
        return 0


async def clear_rate_limit(key: str) -> None:
    try:
        await get_redis_client().delete(key)
    except Exception:
        logger.warning("rate limit clear skipped (redis unavailable)")


class ConcurrencyLimitExceeded(Exception):
    """Raised when the distributed concurrency limit is saturated."""


async def reserve_audio_quota(  # noqa: PLR0913 - atomic counters and optional retry key
    *,
    user_key: str | None,
    org_key: str | None,
    user_limit: int,
    org_limit: int,
    amount: int,
    window_seconds: int,
    operation_key: str | None = None,
) -> bool:
    """Atomically reserve user and organization audio seconds.

    Reservation either increments both enabled counters or neither, so a
    rejected organization quota never silently consumes the user quota. An optional
    operation key is recorded only with a successful reservation in the same script.
    """

    if amount < 0:
        raise ValueError("quota amount must not be negative")
    if window_seconds <= 0:
        raise ValueError("quota window must be positive")
    user_enabled = int(bool(user_key) and user_limit > 0)
    org_enabled = int(bool(org_key) and org_limit > 0)
    if not user_enabled and not org_enabled:
        return True
    try:
        reserved = await get_redis_client().eval(
            _RESERVE_AUDIO_QUOTA,
            3 if operation_key else 2,
            user_key or _UNUSED_KEY,
            org_key or _UNUSED_KEY,
            *([operation_key] if operation_key else []),
            user_limit,
            org_limit,
            amount,
            window_seconds,
            user_enabled,
            org_enabled,
        )
        return int(reserved) == 1
    except Exception:
        if not settings.RATE_LIMIT_FAIL_OPEN:
            raise _service_unavailable() from None
        logger.warning("audio quota reservation skipped (redis unavailable)")
        return True


async def acquire_concurrency_lease(
    key: str, limit: int, ttl_seconds: int, *, fail_closed: bool = False
) -> str | None:
    """Acquire a per-request Redis lease, returning its id or None when full."""

    if limit <= 0:
        return None
    if ttl_seconds <= 0 or not key:
        raise ValueError("concurrency key and positive ttl are required")
    lease = uuid4().hex
    try:
        acquired = await get_redis_client().eval(
            _ACQUIRE_CONCURRENCY_LEASE, 1, key, limit, ttl_seconds, lease
        )
        return lease if int(acquired) == 1 else None
    except Exception:
        if fail_closed or not settings.RATE_LIMIT_FAIL_OPEN:
            raise _service_unavailable() from None
        logger.warning("concurrency lease acquire skipped (redis unavailable)")
        return lease


async def release_concurrency_lease(key: str, lease: str) -> None:
    if not key or not lease:
        return
    try:
        await get_redis_client().eval(_RELEASE_CONCURRENCY_LEASE, 1, key, lease)
    except Exception:
        logger.warning("concurrency lease release skipped (redis unavailable)")


@asynccontextmanager
async def distributed_concurrency_slot(
    *, key: str, limit: int, ttl_seconds: int, fail_closed: bool = False
) -> AsyncIterator[None]:
    """Reusable distributed admission control backed by Redis leases."""

    if fail_closed:
        lease = await acquire_concurrency_lease(key, limit, ttl_seconds, fail_closed=True)
    else:
        lease = await acquire_concurrency_lease(key, limit, ttl_seconds)
    if lease is None:
        raise ConcurrencyLimitExceeded(key)
    try:
        yield
    finally:
        await release_concurrency_lease(key, lease)


def auth_rate_limit_key(request: Request, email: str, *, namespace: str = "auth") -> str:
    client_ip = request.client.host if request.client else "unknown"
    email_hash = hashlib.sha256(email.strip().casefold().encode()).hexdigest()
    return f"rate_limit:{namespace}:{client_ip}:{email_hash}"


def auth_account_rate_limit_key(account: str, *, namespace: str = "auth") -> str:
    account_hash = hashlib.sha256(account.strip().casefold().encode()).hexdigest()
    return f"rate_limit:{namespace}:account:{account_hash}"


def auth_client_rate_limit_key(request: Request, *, namespace: str = "auth") -> str:
    client_ip = request.client.host if request.client else "unknown"
    return f"rate_limit:{namespace}:client:{client_ip}"
