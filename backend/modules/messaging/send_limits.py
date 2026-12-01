"""Shared, bounded provider send admission for all messaging worker replicas."""

import asyncio
import logging

from redis.exceptions import RedisError

from backend.core.cache import get_redis_client
from backend.core.config import settings

from .providers import DeliveryError

logger = logging.getLogger(__name__)

_ADMIT = """
if redis.call('EXISTS', KEYS[1]) == 1 then return -1 end
local count = redis.call('INCR', KEYS[2])
if count == 1 then redis.call('EXPIRE', KEYS[2], 1) end
if count > tonumber(ARGV[1]) then return 0 end
return 1
"""
_FAILURE = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], 60) end
if count >= 5 then redis.call('SET', KEYS[2], '1', 'EX', 30) end
return count
"""


def _keys(provider: str) -> tuple[str, str, str]:
    if provider not in {"telegram", "whatsapp"}:
        raise DeliveryError("provider_disabled")
    prefix = f"ga:messaging:send:{provider}"
    return f"{prefix}:open", f"{prefix}:rate", f"{prefix}:failures"


async def admit_send(provider: str) -> None:
    open_key, rate_key, _ = _keys(provider)
    try:
        async with asyncio.timeout(2):
            result = await get_redis_client().eval(
                _ADMIT, 2, open_key, rate_key, settings.MESSAGING_PROVIDER_SEND_RATE_PER_SECOND
            )
    except (RedisError, TimeoutError):
        logger.warning("Messaging provider send gate unavailable for %s", provider)
        raise DeliveryError("provider_unavailable", retryable=True) from None
    if result == -1:
        raise DeliveryError("provider_unavailable", retryable=True, retry_after_seconds=30)
    if result == 0:
        raise DeliveryError("provider_rate_limited", retryable=True, retry_after_seconds=1)


async def record_send_result(provider: str, *, failed: bool) -> None:
    open_key, _, failures_key = _keys(provider)
    try:
        async with asyncio.timeout(2):
            redis = get_redis_client()
            if failed:
                await redis.eval(_FAILURE, 2, failures_key, open_key)
            else:
                await redis.delete(failures_key)
    except (RedisError, TimeoutError):
        logger.warning("Messaging provider circuit state unavailable for %s", provider)
