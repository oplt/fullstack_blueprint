"""Admission control for durable and interactive speech processing.

Process-local inference is already bounded inside the provider. This module adds
the cross-process lease used by API workers and Celery workers, and renews that
lease while native inference is still running so a long meeting cannot lose its
slot (STT-16).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import HTTPException

from backend.core.cache import get_redis_client
from backend.core.config import settings
from backend.core.rate_limit import (
    acquire_concurrency_lease,
    release_concurrency_lease,
    reserve_audio_quota,
)
from backend.modules.ai.speech.provider import SpeechError, SpeechErrorKind
from backend.modules.speech.config import mode_limits

logger = logging.getLogger(__name__)
_DAILY_QUOTA_WINDOW_SECONDS = 86_400
_RENEW_LEASE = """
local now = redis.call('TIME')
local now_ms = tonumber(now[1]) * 1000 + math.floor(tonumber(now[2]) / 1000)
local expiry = redis.call('ZSCORE', KEYS[1], ARGV[1])
if not expiry or tonumber(expiry) <= now_ms then
    return 0
end
local ttl_ms = tonumber(ARGV[2]) * 1000
redis.call('ZADD', KEYS[1], 'XX', now_ms + ttl_ms, ARGV[1])
local key_ttl = redis.call('PTTL', KEYS[1])
if key_ttl < ttl_ms + 1000 then
    redis.call('PEXPIRE', KEYS[1], ttl_ms + 1000)
end
return 1
"""


async def reserve_speech_quota(
    *,
    user_id: str | None,
    organization_id: str | None,
    duration_seconds: float,
    mode: str,
) -> None:
    if not math.isfinite(duration_seconds) or duration_seconds <= 0:
        raise SpeechError(422, "Recording duration could not be determined")
    limits = mode_limits(mode)
    if limits.daily_user_seconds > 0 and not user_id:
        raise SpeechError(401, "Authentication required for transcription")
    day = datetime.now(UTC).date().isoformat()
    prefix = f"rate_limit:speech:audio:{{{day}}}:{limits.mode}"
    try:
        reserved = await reserve_audio_quota(
            user_key=f"{prefix}:user:{user_id}" if user_id else f"{prefix}:unused:user",
            org_key=(
                f"{prefix}:org:{organization_id}" if organization_id else f"{prefix}:unused:org"
            ),
            user_limit=limits.daily_user_seconds if user_id else 0,
            org_limit=limits.daily_org_seconds if organization_id else 0,
            amount=max(1, math.ceil(duration_seconds)),
            window_seconds=_DAILY_QUOTA_WINDOW_SECONDS,
        )
    except HTTPException as exc:
        raise SpeechError(
            503, "Speech quota service is unavailable", kind=SpeechErrorKind.UNAVAILABLE
        ) from exc
    if not reserved:
        raise SpeechError(429, "Daily transcription limit reached", kind=SpeechErrorKind.RATE_LIMIT)


async def _renew_lease(key: str, lease: str) -> None:
    ttl = settings.STT_CONCURRENCY_SLOT_TTL_SECONDS
    while True:
        await asyncio.sleep(max(1.0, ttl / 3))
        try:
            async with asyncio.timeout(min(5.0, ttl / 3)):
                renewed = await get_redis_client().eval(_RENEW_LEASE, 1, key, lease, ttl)
            if int(renewed) != 1:
                logger.warning("Durable speech lease expired or was lost")
                return
        except Exception:
            logger.warning("Durable speech lease renewal failed; will retry")


@asynccontextmanager
async def transcription_slot(
    *,
    key: str,
    limit: int,
    queue_timeout: float,
    ttl_seconds: int | None = None,
) -> AsyncIterator[None]:
    ttl = ttl_seconds or settings.STT_CONCURRENCY_SLOT_TTL_SECONDS
    loop = asyncio.get_running_loop()
    deadline = loop.time() + queue_timeout
    lease: str | None = None
    while lease is None:
        lease = await acquire_concurrency_lease(key, limit, ttl)
        if lease is not None:
            break
        if loop.time() >= deadline:
            raise SpeechError(
                429,
                "Too many concurrent transcription requests",
                kind=SpeechErrorKind.RATE_LIMIT,
            )
        await asyncio.sleep(0.1)

    heartbeat = asyncio.create_task(_renew_lease(key, lease))
    try:
        yield
    finally:
        heartbeat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await heartbeat
        with contextlib.suppress(Exception):
            async with asyncio.timeout(5):
                await release_concurrency_lease(key, lease)
