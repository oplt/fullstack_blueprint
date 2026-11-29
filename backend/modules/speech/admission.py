"""Single admission-control implementation for all speech workloads.

It combines process-local capacity, Redis-distributed leases, daily audio
quotas and the speech rate limit. Native inference keeps its capacity and lease
until it actually finishes, even if the originating HTTP caller disconnects.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import BoundedSemaphore

from fastapi import Depends, HTTPException

from backend.core.cache import get_redis_client
from backend.core.config import settings
from backend.core.rate_limit import (
    acquire_concurrency_lease,
    check_rate_limit,
    release_concurrency_lease,
    reserve_audio_quota,
)
from backend.modules.identity.dependencies import get_current_user
from backend.modules.identity.models import User
from backend.modules.speech.config import mode_limits
from backend.modules.speech.provider import (
    SpeechError,
    SpeechErrorKind,
    local_worker_count,
)

logger = logging.getLogger(__name__)
_DAILY_QUOTA_WINDOW_SECONDS = 86_400
_PROVIDER_KEY = "rate_limit:speech:provider:leases"
_MEDIA_KEY = "rate_limit:speech:media:leases"
_PROVIDER_LIMIT = (
    local_worker_count()
    if settings.stt_engine == "faster_whisper"
    else settings.STT_MAX_CONCURRENT_REQUESTS
)
_MEDIA_LIMIT = settings.STT_MAX_MEDIA_CONCURRENCY
_REQUEST_LIMIT = _MEDIA_LIMIT + _PROVIDER_LIMIT
_PROVIDER_CAPACITY = BoundedSemaphore(_PROVIDER_LIMIT)
_MEDIA_CAPACITY = BoundedSemaphore(_MEDIA_LIMIT)
_REQUEST_CAPACITY = BoundedSemaphore(_REQUEST_LIMIT)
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


@dataclass(slots=True)
class SlotLease:
    """A process semaphore plus an optional distributed Redis lease."""

    semaphore: BoundedSemaphore
    key: str | None
    lease: str | None
    heartbeat: asyncio.Task[None] | None = None
    released: bool = False
    extra: dict = field(default_factory=dict)


async def enforce_speech_rate_limit(
    current_user: User = Depends(get_current_user),
) -> None:
    if not settings.STT_ENABLED or settings.STT_RATE_LIMIT_REQUESTS <= 0:
        return
    await check_rate_limit(
        f"rate_limit:stt:{current_user.id}",
        settings.STT_RATE_LIMIT_REQUESTS,
        settings.STT_RATE_LIMIT_WINDOW_SECONDS,
    )


async def reserve_speech_quota(
    *,
    user_id: str | None,
    organization_id: str | None,
    duration_seconds: float,
    mode: str,
    operation_id: str | None = None,
) -> None:
    if not math.isfinite(duration_seconds) or duration_seconds <= 0:
        raise SpeechError(422, "Recording duration could not be determined")
    limits = mode_limits(mode)
    if limits.daily_user_seconds > 0 and not user_id:
        raise SpeechError(401, "Authentication required for transcription")
    if operation_id:
        try:
            quota_key = (
                f"rate_limit:speech:quota:{{{datetime.now(UTC).date().isoformat()}}}:"
                f"{limits.mode}:{operation_id}"
            )
            claimed = await get_redis_client().set(
                quota_key, "1", ex=_DAILY_QUOTA_WINDOW_SECONDS, nx=True
            )
            if not claimed:
                return
        except Exception:
            # Fall through to the atomic quota reservation; never silently
            # grant unlimited usage when Redis is unavailable.
            logger.warning("Speech quota idempotency check failed; reserving normally")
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


async def _renew_lease(key: str, lease: str, ttl: int) -> None:
    while True:
        await asyncio.sleep(max(1.0, ttl / 3))
        try:
            async with asyncio.timeout(min(5.0, ttl / 3)):
                renewed = await get_redis_client().eval(_RENEW_LEASE, 1, key, lease, ttl)
            if int(renewed) != 1:
                logger.warning("Speech distributed lease expired or was lost")
                return
        except Exception:
            logger.warning("Speech distributed lease renewal failed; will retry")


async def _acquire_process(semaphore: BoundedSemaphore, queue_timeout: float) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + queue_timeout
    while not semaphore.acquire(blocking=False):
        if loop.time() >= deadline:
            raise SpeechError(503, "Speech service is busy", kind=SpeechErrorKind.UNAVAILABLE)
        await asyncio.sleep(0.05)


async def acquire_slot(
    semaphore: BoundedSemaphore,
    *,
    key: str,
    limit: int,
    queue_timeout: float,
    distributed: bool = True,
) -> SlotLease:
    await _acquire_process(semaphore, queue_timeout)
    lease: str | None = None
    if distributed:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + queue_timeout
        ttl = settings.STT_CONCURRENCY_SLOT_TTL_SECONDS
        while lease is None:
            try:
                lease = await acquire_concurrency_lease(key, limit, ttl)
            except Exception as exc:
                semaphore.release()
                raise SpeechError(
                    503,
                    "Speech admission service is unavailable",
                    kind=SpeechErrorKind.UNAVAILABLE,
                ) from exc
            if lease is not None:
                break
            if loop.time() >= deadline:
                semaphore.release()
                raise SpeechError(
                    429,
                    "Too many concurrent transcription requests",
                    kind=SpeechErrorKind.RATE_LIMIT,
                )
            await asyncio.sleep(0.1)
    handle = SlotLease(semaphore=semaphore, key=key if distributed else None, lease=lease)
    if distributed and lease is not None:
        handle.heartbeat = asyncio.create_task(
            _renew_lease(key, lease, settings.STT_CONCURRENCY_SLOT_TTL_SECONDS)
        )
    return handle


async def release_slot(handle: SlotLease | None) -> None:
    if handle is None or handle.released:
        return
    handle.released = True
    if handle.heartbeat is not None:
        handle.heartbeat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await handle.heartbeat
    if handle.key is not None and handle.lease is not None:
        with contextlib.suppress(Exception):
            async with asyncio.timeout(5):
                await release_concurrency_lease(handle.key, handle.lease)
    handle.semaphore.release()


@asynccontextmanager
async def hold_slot(handle: SlotLease) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await release_slot(handle)


async def acquire_provider_lease() -> SlotLease:
    return await acquire_slot(
        _PROVIDER_CAPACITY,
        key=_PROVIDER_KEY,
        limit=_PROVIDER_LIMIT,
        queue_timeout=settings.STT_PROVIDER_QUEUE_TIMEOUT_SECONDS,
    )


@asynccontextmanager
async def provider_slot() -> AsyncIterator[None]:
    handle = await acquire_provider_lease()
    async with hold_slot(handle):
        yield


@asynccontextmanager
async def media_slot() -> AsyncIterator[None]:
    handle = await acquire_slot(
        _MEDIA_CAPACITY,
        key=_MEDIA_KEY,
        limit=_MEDIA_LIMIT,
        queue_timeout=settings.STT_MEDIA_QUEUE_TIMEOUT_SECONDS,
    )
    async with hold_slot(handle):
        yield


@asynccontextmanager
async def request_slot() -> AsyncIterator[None]:
    await _acquire_process(_REQUEST_CAPACITY, settings.STT_MEDIA_QUEUE_TIMEOUT_SECONDS)
    handle = SlotLease(semaphore=_REQUEST_CAPACITY, key=None, lease=None)
    async with hold_slot(handle):
        yield


def close() -> None:
    """Compatibility hook for lifespan shutdown (native work is left to finish)."""
    return
