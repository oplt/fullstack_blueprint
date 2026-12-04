"""Hierarchical, account-isolated provider send admission and circuit state.

Every Redis key is derived from a hash of a non-secret scope. Global, account
and recipient limits use separate Redis Cluster hash tags so a multi-key Lua
script never spans slots. A Redis outage fails closed before provider I/O.
"""

import asyncio
import hashlib
import logging
from dataclasses import dataclass

from redis.exceptions import RedisError

from backend.core.cache import get_redis_client
from backend.core.config import settings

from .providers import DeliveryError

logger = logging.getLogger(__name__)

CIRCUIT_FAILURE_THRESHOLD = 5
CIRCUIT_FAILURE_WINDOW_SECONDS = 60
CIRCUIT_OPEN_SECONDS = 30
CIRCUIT_HALF_OPEN_SECONDS = 60
HALF_OPEN_PROBE_SECONDS = 5
CIRCUIT_OPEN_STATE = -1
COOLDOWN_STATE = -2

_BUCKET = """
local clock = redis.call('TIME')
local now = tonumber(clock[1]) + tonumber(clock[2]) / 1000000
local rate = tonumber(ARGV[1])
local capacity = tonumber(ARGV[2])
local data = redis.call('HMGET', KEYS[1], 'tokens', 'at')
local tokens = tonumber(data[1])
local at = tonumber(data[2])
if tokens == nil or at == nil then
    tokens = capacity
    at = now
end
tokens = math.min(capacity, tokens + math.max(0, now - at) * rate)
if tokens < 1 then
    local wait = math.max(1, math.ceil((1 - tokens) / rate))
    redis.call('HSET', KEYS[1], 'tokens', tokens, 'at', now)
    redis.call('PEXPIRE', KEYS[1], math.ceil((capacity / rate + 1) * 1000))
    return {0, wait}
end
tokens = tokens - 1
redis.call('HSET', KEYS[1], 'tokens', tokens, 'at', now)
redis.call('PEXPIRE', KEYS[1], math.ceil((capacity / rate + 1) * 1000))
return {1, 0}
"""

_CIRCUIT = """
if redis.call('EXISTS', KEYS[1]) == 1 then
    local ttl = redis.call('PTTL', KEYS[1])
    return {-1, math.max(1, math.ceil(ttl / 1000))}
end
if redis.call('EXISTS', KEYS[2]) == 1 then
    local ttl = redis.call('PTTL', KEYS[2])
    return {-2, math.max(1, math.ceil(ttl / 1000))}
end
if redis.call('EXISTS', KEYS[3]) == 1 then
    local probe = redis.call('SET', KEYS[4], '1', 'NX', 'EX', ARGV[1])
    if probe then
        return {1, 0}
    end
    local ttl = redis.call('PTTL', KEYS[3])
    return {-1, math.max(1, math.ceil(ttl / 1000))}
end
return {1, 0}
"""

_FAILURE = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[2]) end
if count >= tonumber(ARGV[1]) then
    redis.call('SET', KEYS[2], '1', 'EX', ARGV[3])
    redis.call('SET', KEYS[3], '1', 'EX', ARGV[4])
end
return count
"""

_SUCCESS = """
redis.call('DEL', KEYS[1], KEYS[2], KEYS[3], KEYS[4], KEYS[5])
return 1
"""

_COOLDOWN = """
redis.call('SET', KEYS[1], '1', 'EX', ARGV[1])
return 1
"""


@dataclass(frozen=True, slots=True)
class SendGateScope:
    provider: str
    account_scope: str = "deployment"
    recipient: str | None = None


def _normalize(scope: SendGateScope | str) -> SendGateScope:
    return scope if isinstance(scope, SendGateScope) else SendGateScope(provider=scope)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def _account_tag(provider: str, account_scope: str) -> str:
    return _digest(f"account:{provider}:{account_scope}")


def _global_tag(provider: str) -> str:
    return _digest(f"global:{provider}")


def _recipient_tag(provider: str, account_scope: str, recipient: str) -> str:
    return _digest(f"recipient:{provider}:{account_scope}:{recipient}")


@dataclass(frozen=True, slots=True)
class AccountKeys:
    open: str
    cool: str
    half: str
    probe: str
    failures: str
    bucket: str


def _account_keys(scope: SendGateScope) -> AccountKeys:
    tag = _account_tag(scope.provider, scope.account_scope)
    prefix = f"ga:messaging:send:{{{tag}}}"
    return AccountKeys(
        open=f"{prefix}:open",
        cool=f"{prefix}:cool",
        half=f"{prefix}:half",
        probe=f"{prefix}:probe",
        failures=f"{prefix}:failures",
        bucket=f"{prefix}:bucket",
    )


def _global_bucket_key(provider: str) -> str:
    tag = _global_tag(provider)
    return f"ga:messaging:send:{{{tag}}}:bucket"


def _recipient_bucket_key(scope: SendGateScope) -> str | None:
    if not scope.recipient:
        return None
    tag = _recipient_tag(scope.provider, scope.account_scope, scope.recipient)
    return f"ga:messaging:send:{{{tag}}}:bucket"


async def _consume_bucket(redis, key: str, *, rate: int, capacity: int) -> int:
    result = await redis.eval(_BUCKET, 1, key, rate, max(1, capacity))
    allowed, wait = int(result[0]), int(result[1])
    if not allowed:
        raise DeliveryError(
            "provider_rate_limited", retryable=True, retry_after_seconds=max(1, wait)
        )
    return wait


async def _check_circuit(redis, scope: SendGateScope) -> None:
    keys = _account_keys(scope)
    result = await redis.eval(
        _CIRCUIT,
        4,
        keys.open,
        keys.cool,
        keys.half,
        keys.probe,
        max(HALF_OPEN_PROBE_SECONDS, int(settings.MESSAGING_SEND_TIMEOUT_SECONDS) + 5),
    )
    state, wait = int(result[0]), int(result[1])
    if state == CIRCUIT_OPEN_STATE:
        raise DeliveryError(
            "provider_unavailable", retryable=True, retry_after_seconds=max(1, wait)
        )
    if state == COOLDOWN_STATE:
        raise DeliveryError(
            "provider_rate_limited", retryable=True, retry_after_seconds=max(1, wait)
        )


async def admit_send(scope: SendGateScope | str) -> None:
    """Admit one provider attempt under circuit, global, account and recipient limits."""
    normalized = _normalize(scope)
    if normalized.provider not in {"telegram", "whatsapp"}:
        raise DeliveryError("provider_disabled")
    try:
        async with asyncio.timeout(2):
            redis = get_redis_client()
            await _check_circuit(redis, normalized)
            await _consume_bucket(
                redis,
                _global_bucket_key(normalized.provider),
                rate=settings.MESSAGING_GLOBAL_SEND_RATE_PER_SECOND,
                capacity=settings.MESSAGING_GLOBAL_SEND_RATE_PER_SECOND,
            )
            await _consume_bucket(
                redis,
                _account_keys(normalized).bucket,
                rate=settings.MESSAGING_PROVIDER_SEND_RATE_PER_SECOND,
                capacity=settings.MESSAGING_PROVIDER_SEND_RATE_PER_SECOND,
            )
            recipient_key = _recipient_bucket_key(normalized)
            if recipient_key:
                await _consume_bucket(
                    redis,
                    recipient_key,
                    rate=settings.MESSAGING_RECIPIENT_SEND_RATE_PER_SECOND,
                    capacity=max(1, settings.MESSAGING_RECIPIENT_SEND_RATE_PER_SECOND),
                )
    except (RedisError, TimeoutError):
        logger.warning("Messaging send gate unavailable for provider %s", normalized.provider)
        raise DeliveryError("provider_unavailable", retryable=True) from None


def classify_delivery_failure(exc: DeliveryError) -> str:
    """Map provider errors to circuit-relevant outcomes.

    Permanent recipient/auth rejections and provider rate limits must never open
    a shared circuit. Timeouts, transport errors and 5xx are transient.
    """
    if exc.code == "provider_rate_limited":
        return "rate_limited"
    if exc.code in {"provider_auth_failed", "provider_rejected"}:
        return "permanent"
    if exc.uncertain or exc.code in {
        "provider_unavailable",
        "provider_timeout",
        "delivery_timeout",
        "delivery_unconfirmed",
        "invalid_provider_response",
    }:
        return "transient"
    return "permanent"


async def record_send_result(
    scope: SendGateScope | str,
    *,
    outcome: str | None = None,
    failed: bool | None = None,
    retry_after_seconds: int | None = None,
) -> None:
    """Record only the affected account's circuit/cooldown state.

    ``outcome`` is one of success, transient, rate_limited or permanent. The
    legacy ``failed`` boolean maps to transient/success for compatibility.
    """
    normalized = _normalize(scope)
    resolved = outcome or ("transient" if failed else "success")
    keys = _account_keys(normalized)
    try:
        async with asyncio.timeout(2):
            redis = get_redis_client()
            if resolved == "success":
                await redis.eval(
                    _SUCCESS,
                    5,
                    keys.open,
                    keys.half,
                    keys.cool,
                    keys.probe,
                    keys.failures,
                )
            elif resolved == "rate_limited":
                wait = max(1, retry_after_seconds or 1)
                await redis.eval(_COOLDOWN, 1, keys.cool, wait)
            elif resolved == "transient":
                await redis.eval(
                    _FAILURE,
                    3,
                    keys.failures,
                    keys.open,
                    keys.half,
                    CIRCUIT_FAILURE_THRESHOLD,
                    CIRCUIT_FAILURE_WINDOW_SECONDS,
                    CIRCUIT_OPEN_SECONDS,
                    CIRCUIT_HALF_OPEN_SECONDS,
                )
            # Permanent recipient/auth failures intentionally leave the circuit
            # closed so one bad recipient cannot block the account or provider.
    except (RedisError, TimeoutError):
        # Telemetry/circuit state is advisory after provider I/O; never undo a
        # known acceptance or failure because Redis is unavailable.
        logger.warning("Messaging circuit state unavailable for provider %s", normalized.provider)
