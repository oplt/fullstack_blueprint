"""Hierarchical, account-isolated provider send admission and circuit state.

Every Redis key is derived from a hash of a non-secret scope. Global, account
and recipient limits use separate Redis Cluster hash tags so a multi-key Lua
script never spans slots. A Redis outage fails closed before provider I/O.
"""

import asyncio
import hashlib
import logging
from dataclasses import dataclass
from uuid import uuid4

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
CIRCUIT_PROBE_TOKEN_INDEX = 2
# Redis cooldowns are advisory to the durable job deadline; an absurd provider
# hint must not create an unbounded key. Jobs already fail on their own deadline
# when the requested retry cannot fit, so this is only a safe storage bound.
MAX_PROVIDER_COOLDOWN_SECONDS = 86_400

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
    return {-1, math.max(1, math.ceil(ttl / 1000)), ''}
end
if redis.call('EXISTS', KEYS[2]) == 1 then
    local ttl = redis.call('PTTL', KEYS[2])
    return {-2, math.max(1, math.ceil(ttl / 1000)), ''}
end
if redis.call('EXISTS', KEYS[3]) == 1 then
    local probe = redis.call('SET', KEYS[4], ARGV[2], 'NX', 'EX', ARGV[1])
    if probe then
        return {1, 0, ARGV[2]}
    end
    local ttl = redis.call('PTTL', KEYS[3])
    return {-1, math.max(1, math.ceil(ttl / 1000)), ''}
end
return {1, 0, ''}
"""

_FAILURE = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[2]) end
-- Any newer failure invalidates an in-flight half-open probe so its late
-- success cannot close the circuit after this attempt.
redis.call('DEL', KEYS[4])
if count >= tonumber(ARGV[1]) then
    redis.call('SET', KEYS[2], '1', 'EX', ARGV[3])
    redis.call('SET', KEYS[3], '1', 'EX', ARGV[4])
end
return count
"""

_SUCCESS = """
local probe = ARGV[1]
if probe ~= '' then
    local current = redis.call('GET', KEYS[3])
    if current == probe then
        -- Only delete the cooldown/opens if this is the exact probe that opened
        -- the circuit; do not unconditionally clear a newer cooldown that a
        -- later 429/rate_limit may have set during this in-flight request.
        redis.call('DEL', KEYS[1], KEYS[3], KEYS[4])
    end
else
    -- An ordinary in-flight success may predate a newer failure. Never close a
    -- circuit opened after it started; only reset the idle failure counter.
    -- Preserve an existing cooldown key so a concurrent 429 is not lost.
    if redis.call('EXISTS', KEYS[1]) == 0 and redis.call('EXISTS', KEYS[2]) == 0 then
        redis.call('DEL', KEYS[4])
    end
end
return 1
"""

_COOLDOWN = """
local requested = tonumber(ARGV[1])
local ttl = redis.call('PTTL', KEYS[1])
if ttl < 0 then ttl = 0 end
-- Retain the longer of the existing PTTL and the newly requested duration.
-- This prevents a short provider hint from overwriting a longer cooldown
-- that was already in place from a prior 429/rate_limit event.
local millis = math.max(ttl, requested * 1000)
redis.call('SET', KEYS[1], '1', 'PX', millis)
return math.ceil(millis / 1000)
"""

_RELEASE_PROBE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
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


async def _check_circuit(redis, scope: SendGateScope) -> str | None:
    keys = _account_keys(scope)
    probe_token = str(uuid4())
    result = await redis.eval(
        _CIRCUIT,
        4,
        keys.open,
        keys.cool,
        keys.half,
        keys.probe,
        max(HALF_OPEN_PROBE_SECONDS, int(settings.MESSAGING_SEND_TIMEOUT_SECONDS) + 5),
        probe_token,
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
    token = result[CIRCUIT_PROBE_TOKEN_INDEX] if len(result) > CIRCUIT_PROBE_TOKEN_INDEX else ""
    return probe_token if token == probe_token else None


async def _release_probe(redis, scope: SendGateScope, probe_token: str) -> None:
    """Best-effort probe release when a later hierarchical gate denied."""
    try:
        await redis.eval(
            _RELEASE_PROBE,
            1,
            _account_keys(scope).probe,
            probe_token,
        )
    except RedisError:
        logger.warning("Messaging send probe release failed for %s", scope.provider)


async def admit_send(scope: SendGateScope | str) -> str | None:
    """Admit one provider attempt under circuit, recipient, account and global limits.

    Returns the half-open probe token when this admission owns the single
    allowed probe; otherwise ``None``. More specific buckets are consumed first
    so a global token is not spent when this recipient or account is already
    saturated. A denied later bucket releases an unused probe token.
    """
    normalized = _normalize(scope)
    if normalized.provider not in {"telegram", "whatsapp"}:
        raise DeliveryError("provider_disabled")
    try:
        async with asyncio.timeout(2):
            redis = get_redis_client()
            probe_token = await _check_circuit(redis, normalized)
            try:
                recipient_key = _recipient_bucket_key(normalized)
                if recipient_key:
                    await _consume_bucket(
                        redis,
                        recipient_key,
                        rate=settings.MESSAGING_RECIPIENT_SEND_RATE_PER_SECOND,
                        capacity=max(1, settings.MESSAGING_RECIPIENT_SEND_RATE_PER_SECOND),
                    )
                await _consume_bucket(
                    redis,
                    _account_keys(normalized).bucket,
                    rate=settings.MESSAGING_PROVIDER_SEND_RATE_PER_SECOND,
                    capacity=settings.MESSAGING_PROVIDER_SEND_RATE_PER_SECOND,
                )
                await _consume_bucket(
                    redis,
                    _global_bucket_key(normalized.provider),
                    rate=settings.MESSAGING_GLOBAL_SEND_RATE_PER_SECOND,
                    capacity=settings.MESSAGING_GLOBAL_SEND_RATE_PER_SECOND,
                )
            except DeliveryError:
                if probe_token:
                    await _release_probe(redis, normalized, probe_token)
                raise
            return probe_token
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


def _cooldown_seconds(retry_after_seconds: int | None) -> int:
    try:
        seconds = int(retry_after_seconds or 1)
    except (TypeError, ValueError):
        seconds = 1
    seconds = max(1, seconds)
    if seconds > MAX_PROVIDER_COOLDOWN_SECONDS:
        logger.warning(
            "Provider retry-after exceeded safe Redis cooldown bound (%s > %s)",
            seconds,
            MAX_PROVIDER_COOLDOWN_SECONDS,
        )
        seconds = MAX_PROVIDER_COOLDOWN_SECONDS
    return seconds


async def record_send_result(
    scope: SendGateScope | str,
    *,
    outcome: str | None = None,
    failed: bool | None = None,
    retry_after_seconds: int | None = None,
    probe_token: str | None = None,
) -> None:
    """Record only the affected account's circuit/cooldown state.

    ``outcome`` is one of success, transient, rate_limited or permanent. The
    legacy ``failed`` boolean maps to transient/success for compatibility.
    ``probe_token`` is the half-open probe identity captured at admission; only
    that exact probe may close the circuit on success.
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
                    4,
                    keys.open,
                    keys.half,
                    keys.probe,
                    keys.failures,
                    probe_token or "",
                )
            elif resolved == "rate_limited":
                wait = _cooldown_seconds(retry_after_seconds)
                await redis.eval(_COOLDOWN, 1, keys.cool, wait)
            elif resolved == "transient":
                await redis.eval(
                    _FAILURE,
                    4,
                    keys.failures,
                    keys.open,
                    keys.half,
                    keys.probe,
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
