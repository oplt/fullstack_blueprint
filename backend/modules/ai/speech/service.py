"""Speech ingestion, admission control, audio quotas and optional persistence.

The existing transcription endpoint remains synchronous from the caller's
perspective. Once inference is admitted, a tracked task owns its capacity
until completion, even if the HTTP request is cancelled or times out.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, UploadFile

from backend.core.cache import get_redis_client
from backend.core.config import settings
from backend.core.observability import prometheus_metrics
from backend.core.rate_limit import (
    acquire_concurrency_lease,
    release_concurrency_lease,
    reserve_audio_quota,
)
from backend.core.storage import (
    ObjectStorage,
    ObjectStorageError,
    StorageNotConfiguredError,
    object_storage,
)
from backend.modules.ai.reliability import ProviderConcurrency
from backend.modules.ai.speech.media import AudioInfo, inspect_audio
from backend.modules.ai.speech.provider import (
    ConfigurableSpeechProvider,
    SpeechError,
    SpeechProvider,
    local_worker_count,
)
from backend.modules.ai.speech.schemas import TranscriptionResponse

logger = logging.getLogger(__name__)
_WEBM = b"\x1a\x45\xdf\xa3"
_MP3_SYNC_BYTE = 0xFF
_MP3_SYNC_MASK = 0xE0
_MP3_MIN_BYTES = 2
_DAILY_QUOTA_WINDOW_SECONDS = 86_400
_PROVIDER_ADMISSION_KEY = "rate_limit:stt:provider:leases"
_MEDIA_ADMISSION_KEY = "rate_limit:stt:media:leases"
_PRIVATE_CACHE_CONTROL = "private, no-store"
# Local inference admission is derived from the native worker pool size so the
# number of admitted requests can never exceed the number of executor threads.
# The HTTP engine uses its own provider-level concurrency setting.
_ENGINE = settings.stt_engine
_PROVIDER_LIMIT = (
    local_worker_count() if _ENGINE == "faster_whisper" else settings.STT_MAX_CONCURRENT_REQUESTS
)
_MEDIA_LIMIT = settings.STT_MAX_MEDIA_CONCURRENCY

Inspector = Callable[[bytes, str], Awaitable[AudioInfo]]
_concurrency = ProviderConcurrency(_PROVIDER_LIMIT)
_media_concurrency = ProviderConcurrency(_MEDIA_LIMIT)
# Bound the number of requests holding full audio/PCM buffers in this process.
_request_concurrency = ProviderConcurrency(_MEDIA_LIMIT + _PROVIDER_LIMIT)
_inflight: set[asyncio.Task[TranscriptionResponse]] = set()

# Renew only an existing, unexpired lease, using Redis server time.
# Never resurrect an expired lease or remove another worker's lease.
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


def _audio_format(audio: bytes) -> tuple[str, str]:
    """Cheap signature prefilter; FFmpeg remains authoritative.

    The accepted container set must match ``media._DEMUXERS`` so MP3 and FLAC
    are not advertised by the frontend while being rejected here.
    """
    if audio.startswith(_WEBM):
        return "recording.webm", "audio/webm"
    if audio[4:8] == b"ftyp":
        return "recording.m4a", "audio/mp4"
    if audio.startswith(b"OggS"):
        return "recording.ogg", "audio/ogg"
    if audio.startswith(b"RIFF") and audio[8:12] == b"WAVE":
        return "recording.wav", "audio/wav"
    if audio.startswith(b"fLaC"):
        return "recording.flac", "audio/flac"
    if audio.startswith(b"ID3") or (
        len(audio) >= _MP3_MIN_BYTES
        and audio[0] == _MP3_SYNC_BYTE
        and (audio[1] & _MP3_SYNC_MASK) == _MP3_SYNC_MASK
    ):
        return "recording.mp3", "audio/mpeg"
    raise SpeechError(415, "Unsupported audio container")


async def _reserve_daily_audio_quota(
    user_id: str | None,
    organization_id: str | None,
    duration_seconds: float,
    *,
    mode: str = "dictation",
) -> None:
    if not math.isfinite(duration_seconds) or duration_seconds <= 0:
        raise SpeechError(422, "Recording duration could not be determined")
    user_limit = settings.stt_daily_audio_limit(mode)
    org_limit = settings.stt_org_audio_limit(mode)
    if user_limit > 0 and not user_id:
        raise SpeechError(401, "Authentication required for transcription")
    # Keep both Redis keys in the same cluster hash slot, but explicitly
    # disable the organization counter for personal requests. Meeting and
    # dictation budgets are tracked independently.
    day = datetime.now(UTC).date().isoformat()
    prefix = f"rate_limit:stt:audio:{{{day}}}:{mode}"
    try:
        reserved = await reserve_audio_quota(
            user_key=f"{prefix}:user:{user_id}" if user_id else f"{prefix}:unused:user",
            org_key=(
                f"{prefix}:org:{organization_id}" if organization_id else f"{prefix}:unused:org"
            ),
            user_limit=user_limit if user_id else 0,
            org_limit=org_limit if organization_id else 0,
            amount=max(1, math.ceil(duration_seconds)),
            window_seconds=_DAILY_QUOTA_WINDOW_SECONDS,
        )
    except HTTPException as exc:
        raise SpeechError(503, "Speech quota service is unavailable") from exc
    if not reserved:
        raise SpeechError(429, "Daily transcription limit reached")


async def _acquire_slot(
    semaphore: ProviderConcurrency,
    key: str,
    limit: int,
    queue_timeout: float,
) -> str:
    """Acquire process-local and distributed capacity with a bounded wait."""
    acquired = False
    lease = None
    try:
        async with asyncio.timeout(queue_timeout):
            await semaphore.acquire()
            acquired = True
            lease = await acquire_concurrency_lease(
                key, limit, settings.STT_CONCURRENCY_SLOT_TTL_SECONDS
            )
            if lease is None:
                raise SpeechError(429, "Too many concurrent transcription requests")
        return lease
    except BaseException as exc:
        try:
            if lease is not None:
                async with asyncio.timeout(5):
                    await release_concurrency_lease(key, lease)
        except Exception:
            logger.warning("Speech distributed lease cleanup failed; awaiting expiry")
        finally:
            if acquired:
                semaphore.release()
        if isinstance(exc, (TimeoutError, HTTPException)):
            raise SpeechError(503, "Speech service is busy or unavailable") from exc
        raise


async def _renew_lease(key: str, lease: str) -> None:
    ttl = settings.STT_CONCURRENCY_SLOT_TTL_SECONDS
    while True:
        await asyncio.sleep(max(1.0, ttl / 3))
        try:
            async with asyncio.timeout(min(5.0, ttl / 3)):
                renewed = await get_redis_client().eval(_RENEW_LEASE, 1, key, lease, ttl)
            if int(renewed) != 1:
                logger.warning("Speech distributed lease expired or was lost")
                return
        except Exception:
            # A running native inference cannot be killed safely here. Retain
            # the local semaphore and retry renewal while the job is active.
            logger.warning("Speech distributed lease renewal failed")


@asynccontextmanager
async def _hold_slot(semaphore: ProviderConcurrency, key: str, lease: str) -> AsyncIterator[None]:
    heartbeat = asyncio.create_task(_renew_lease(key, lease))
    try:
        yield
    finally:
        heartbeat.cancel()
        try:
            with suppress(asyncio.CancelledError):
                await heartbeat
            # Redis clients may not have a configured socket timeout.
            async with asyncio.timeout(5):
                await release_concurrency_lease(key, lease)
        except Exception:
            logger.warning("Speech distributed lease cleanup failed; awaiting expiry")
        finally:
            semaphore.release()


def _track_task(task: asyncio.Task[TranscriptionResponse]) -> None:
    """Keep detached work alive and consume exceptions after disconnects."""
    _inflight.add(task)

    def done(completed: asyncio.Task[TranscriptionResponse]) -> None:
        _inflight.discard(completed)
        if not completed.cancelled():
            completed.exception()

    task.add_done_callback(done)


def _execution_timeout() -> float:
    return float(
        getattr(settings, "STT_EXECUTION_TIMEOUT_SECONDS", settings.AI_REQUEST_TIMEOUT_SECONDS)
    )


class SpeechService:
    def __init__(
        self,
        provider: SpeechProvider | None = None,
        inspector: Inspector | None = None,
        *,
        storage: ObjectStorage | None = None,
        persist_recordings: bool | None = None,
    ) -> None:
        self.provider = provider if provider is not None else ConfigurableSpeechProvider()
        self.inspector = inspector if inspector is not None else inspect_audio
        self.storage = storage if storage is not None else object_storage
        # Explicit opt-in: never silently retain a user's microphone audio.
        self.persist_recordings = (
            bool(getattr(settings, "STT_PERSIST_RECORDINGS", False))
            if persist_recordings is None
            else persist_recordings
        )

    def _check_storage(self, user_id: str | None) -> None:
        if not self.persist_recordings:
            return
        if not user_id:
            raise SpeechError(401, "Authentication required to save recordings")
        if not self.storage.is_configured or settings.STORAGE_PUBLIC_READ:
            raise SpeechError(503, "Private speech storage is unavailable")

    async def _inspect(self, audio: bytes, filename: str) -> AudioInfo:
        lease = await _acquire_slot(
            _media_concurrency,
            _MEDIA_ADMISSION_KEY,
            _MEDIA_LIMIT,
            settings.STT_MEDIA_QUEUE_TIMEOUT_SECONDS,
        )
        async with _hold_slot(_media_concurrency, _MEDIA_ADMISSION_KEY, lease):
            try:
                async with asyncio.timeout(2 * settings.STT_MEDIA_INSPECTION_SECONDS + 5):
                    return await self.inspector(audio, filename)
            except TimeoutError as exc:
                raise SpeechError(422, "Recording could not be inspected") from exc

    async def _put(self, key: str, body: bytes, content_type: str) -> None:
        try:
            await self.storage.upload_bytes(
                object_key=key,
                body=body,
                content_type=content_type,
                cache_control=_PRIVATE_CACHE_CONTROL,
            )
        except (ObjectStorageError, StorageNotConfiguredError) as exc:
            raise SpeechError(503, "Recording could not be saved") from exc

    async def _save_manifest(self, key: str, manifest: dict[str, Any]) -> None:
        await self._put(
            key,
            json.dumps(manifest, ensure_ascii=False, allow_nan=False).encode("utf-8"),
            "application/json",
        )

    async def _begin_recording(
        self,
        audio: bytes,
        filename: str,
        content_type: str,
        info: AudioInfo,
        user_id: str | None,
        organization_id: str | None,
    ) -> tuple[str, dict[str, Any]]:
        recording_id = uuid4().hex
        # Do not interpolate untrusted identifiers into storage paths.
        owner_scope = hashlib.sha256(
            json.dumps([organization_id, user_id], separators=(",", ":")).encode()
        ).hexdigest()
        prefix = f"speech/private/{owner_scope}/{recording_id}"
        audio_key = f"{prefix}/{filename}"
        manifest_key = f"{prefix}/manifest.json"
        manifest: dict[str, Any] = {
            "schema_version": 1,
            "recording_id": recording_id,
            "owner_id": user_id,
            "organization_id": organization_id,
            "created_at": datetime.now(UTC).isoformat(),
            "status": "uploading",
            "audio": {
                "object_key": audio_key,
                "content_type": content_type,
                "size_bytes": len(audio),
                "sha256": hashlib.sha256(audio).hexdigest(),
                "duration_seconds": info.duration_seconds,
                "codec": info.codec,
                "channels": info.channels,
                "sample_rate": info.sample_rate,
            },
        }
        # Write the manifest first so a partial upload is discoverable by a
        # storage reconciliation job instead of leaving an untracked asset.
        await self._save_manifest(manifest_key, manifest)
        try:
            await self._put(audio_key, audio, content_type)
            manifest["status"] = "processing"
            await self._save_manifest(manifest_key, manifest)
        except SpeechError:
            await self._mark_failed(manifest_key, manifest, "storage_failed")
            raise
        return manifest_key, manifest

    async def _mark_failed(self, key: str, manifest: dict[str, Any], reason: str) -> None:
        manifest.update(
            status="failed",
            error=reason,
            updated_at=datetime.now(UTC).isoformat(),
        )
        try:
            await self._save_manifest(key, manifest)
        except SpeechError:
            logger.warning("Speech recording failure state could not be saved")

    async def _run_admitted(
        self,
        lease: str,
        audio: bytes,
        filename: str,
        content_type: str,
        info: AudioInfo,
        user_id: str | None,
        organization_id: str | None,
        mode: str,
    ) -> TranscriptionResponse:
        async with _hold_slot(_concurrency, _PROVIDER_ADMISSION_KEY, lease):
            # Charge only admitted attempts, not requests rejected by the
            # queue. Failed attempts are intentionally not refunded: providers
            # may already have consumed resources or incurred charges.
            await _reserve_daily_audio_quota(
                user_id, organization_id, info.duration_seconds, mode=mode
            )
            saved = None
            if self.persist_recordings:
                saved = await self._begin_recording(
                    audio, filename, content_type, info, user_id, organization_id
                )
            started = time.perf_counter()
            try:
                if info.normalized_pcm:
                    result = await self.provider.transcribe(
                        info.normalized_audio,
                        "recording.wav",
                        "audio/wav",
                        pcm=info.normalized_pcm,
                    )
                else:
                    result = await self.provider.transcribe(
                        info.normalized_audio, "recording.wav", "audio/wav"
                    )
            except SpeechError:
                if saved is not None:
                    await self._mark_failed(*saved, "provider_failed")
                raise
            except Exception as exc:
                if saved is not None:
                    await self._mark_failed(*saved, "provider_failed")
                # Do not log raw provider payloads, transcripts or audio.
                logger.error("Speech provider failed: %s", type(exc).__name__)
                raise SpeechError(502, "Speech provider request failed") from exc
            finally:
                prometheus_metrics.stt_provider_duration_seconds.observe(
                    time.perf_counter() - started
                )
            if saved is not None:
                key, manifest = saved
                manifest.update(
                    status="completed",
                    updated_at=datetime.now(UTC).isoformat(),
                    transcript=result.model_dump(mode="json"),
                )
                # Do not return a successful response if persistence was
                # requested but the final transcript could not be saved.
                await self._save_manifest(key, manifest)
            return result

    async def _provider_transcribe(
        self,
        audio: bytes,
        filename: str,
        content_type: str,
        info: AudioInfo,
        user_id: str | None,
        organization_id: str | None,
        mode: str,
    ) -> TranscriptionResponse:
        lease = await _acquire_slot(
            _concurrency,
            _PROVIDER_ADMISSION_KEY,
            _PROVIDER_LIMIT,
            settings.STT_PROVIDER_QUEUE_TIMEOUT_SECONDS,
        )
        task = asyncio.create_task(
            self._run_admitted(
                lease, audio, filename, content_type, info, user_id, organization_id, mode
            )
        )
        _track_task(task)
        # A deadline for the HTTP caller is not a hard native inference
        # timeout. Shield the owning task so its lease remains held until
        # inference and optional persistence actually finish.
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=_execution_timeout())
        except TimeoutError as exc:
            raise SpeechError(504, "Transcription timed out") from exc

    async def transcribe(
        self,
        file: UploadFile,
        *,
        user_id: str | None = None,
        organization_id: str | None = None,
        mode: str = "dictation",
    ) -> TranscriptionResponse:
        if not settings.STT_ENABLED:
            raise SpeechError(404, "Speech transcription is disabled")
        started = time.perf_counter()
        status = "error"
        admitted = False
        prometheus_metrics.stt_active_requests.inc()
        try:
            self._check_storage(user_id)
            if file.size is not None and file.size > settings.STT_MAX_AUDIO_BYTES:
                raise SpeechError(413, "Recording is too large")
            try:
                async with asyncio.timeout(settings.STT_MEDIA_QUEUE_TIMEOUT_SECONDS):
                    await _request_concurrency.acquire()
                    admitted = True
            except TimeoutError as exc:
                raise SpeechError(503, "Speech service is busy") from exc
            audio = await file.read(settings.STT_MAX_AUDIO_BYTES + 1)
            if not audio:
                raise SpeechError(422, "Recording is empty")
            if len(audio) > settings.STT_MAX_AUDIO_BYTES:
                raise SpeechError(413, "Recording is too large")
            filename, content_type = _audio_format(audio)
            info = await self._inspect(audio, filename)
            prometheus_metrics.stt_audio_duration_seconds.observe(info.duration_seconds)
            prometheus_metrics.stt_audio_size_bytes.observe(len(audio))
            result = await self._provider_transcribe(
                audio, filename, content_type, info, user_id, organization_id, mode
            )
            status = "success"
            return result
        except SpeechError as exc:
            prometheus_metrics.stt_errors_total.labels(kind=str(exc.status_code)).inc()
            raise
        except asyncio.CancelledError:
            # Retain the existing success/error metric label contract.
            prometheus_metrics.stt_errors_total.labels(kind="499").inc()
            raise
        finally:
            if admitted:
                _request_concurrency.release()
            prometheus_metrics.stt_requests_total.labels(status=status).inc()
            prometheus_metrics.stt_request_duration_seconds.observe(time.perf_counter() - started)
            prometheus_metrics.stt_active_requests.dec()
