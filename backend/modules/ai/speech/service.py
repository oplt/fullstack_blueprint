from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from fastapi import UploadFile

from backend.core.config import settings
from backend.core.observability import prometheus_metrics
from backend.core.rate_limit import (
    acquire_concurrency_lease,
    release_concurrency_lease,
    reserve_audio_quota,
)
from backend.modules.ai.reliability import ProviderConcurrency
from backend.modules.ai.speech.media import AudioInfo, inspect_audio
from backend.modules.ai.speech.providers.base import SpeechError, SpeechProvider
from backend.modules.ai.speech.providers.openai import OpenAISpeechProvider
from backend.modules.ai.speech.schemas import TranscriptionResponse

# Browser recording containers. These signatures are a prefilter, not a media decoder.
_WEBM = b"\x1a\x45\xdf\xa3"
_DAILY_QUOTA_WINDOW_SECONDS = 86_400
_PROVIDER_ADMISSION_KEY = "rate_limit:stt:provider:leases"
_MEDIA_ADMISSION_KEY = "rate_limit:stt:media:leases"

Inspector = Callable[[bytes, str], Awaitable[AudioInfo]]
_concurrency = ProviderConcurrency(settings.STT_MAX_CONCURRENT_REQUESTS)
_media_concurrency = ProviderConcurrency(settings.STT_MAX_MEDIA_CONCURRENCY)


def _audio_format(audio: bytes) -> tuple[str, str]:
    if audio.startswith(_WEBM):
        return "recording.webm", "audio/webm"
    if audio[4:8] == b"ftyp":
        return "recording.m4a", "audio/mp4"
    if audio.startswith(b"OggS"):
        return "recording.ogg", "audio/ogg"
    if audio.startswith(b"RIFF") and audio[8:12] == b"WAVE":
        return "recording.wav", "audio/wav"
    raise SpeechError(415, "Unsupported audio container")


async def _reserve_daily_audio_quota(
    user_id: str | None,
    organization_id: str | None,
    duration_seconds: float,
) -> None:
    day = datetime.now(UTC).date().isoformat()
    prefix = f"rate_limit:stt:audio:{{{day}}}"
    reserved = await reserve_audio_quota(
        user_key=f"{prefix}:user:{user_id}" if user_id else f"{prefix}:unused:user",
        org_key=(f"{prefix}:org:{organization_id}" if organization_id else f"{prefix}:unused:org"),
        user_limit=settings.STT_DAILY_AUDIO_SECONDS_PER_USER,
        org_limit=settings.STT_DAILY_AUDIO_SECONDS_PER_ORGANIZATION,
        amount=max(1, math.ceil(duration_seconds)),
        window_seconds=_DAILY_QUOTA_WINDOW_SECONDS,
    )
    if not reserved:
        raise SpeechError(429, "Daily transcription limit reached")


class SpeechService:
    def __init__(
        self,
        provider: SpeechProvider | None = None,
        inspector: Inspector | None = None,
    ) -> None:
        self.provider = provider if provider is not None else OpenAISpeechProvider()
        self.inspector = inspector if inspector is not None else inspect_audio

    async def _inspect(self, audio: bytes, filename: str) -> AudioInfo:
        budget = (
            settings.STT_MEDIA_QUEUE_TIMEOUT_SECONDS + 2 * settings.STT_MEDIA_INSPECTION_SECONDS
        )
        try:
            async with asyncio.timeout(budget):
                await _media_concurrency.acquire()
                try:
                    lease = await acquire_concurrency_lease(
                        _MEDIA_ADMISSION_KEY,
                        settings.STT_MAX_MEDIA_CONCURRENCY,
                        settings.STT_CONCURRENCY_SLOT_TTL_SECONDS,
                    )
                    if lease is None:
                        raise SpeechError(429, "Too many concurrent transcription requests")
                except BaseException:
                    _media_concurrency.release()
                    raise
        except TimeoutError:
            raise SpeechError(503, "Speech service is busy") from None

        try:
            return await self.inspector(audio, filename)
        finally:
            await release_concurrency_lease(_MEDIA_ADMISSION_KEY, lease)
            _media_concurrency.release()

    async def _provider_transcribe(
        self, audio: bytes, filename: str, content_type: str
    ) -> TranscriptionResponse:
        try:
            async with asyncio.timeout(settings.STT_PROVIDER_QUEUE_TIMEOUT_SECONDS):
                await _concurrency.acquire()
                try:
                    lease = await acquire_concurrency_lease(
                        _PROVIDER_ADMISSION_KEY,
                        settings.STT_MAX_CONCURRENT_REQUESTS,
                        settings.STT_CONCURRENCY_SLOT_TTL_SECONDS,
                    )
                    if lease is None:
                        raise SpeechError(429, "Too many concurrent transcription requests")
                except BaseException:
                    _concurrency.release()
                    raise
        except TimeoutError:
            raise SpeechError(503, "Speech service is busy") from None

        try:
            # The provider execution timeout starts only after admission.
            return await self.provider.transcribe(audio, filename, content_type)
        finally:
            await release_concurrency_lease(_PROVIDER_ADMISSION_KEY, lease)
            _concurrency.release()

    async def transcribe(
        self,
        file: UploadFile,
        *,
        user_id: str | None = None,
        organization_id: str | None = None,
    ) -> TranscriptionResponse:
        if not settings.STT_ENABLED:
            raise SpeechError(404, "Speech transcription is disabled")

        started = time.perf_counter()
        status = "error"
        prometheus_metrics.stt_active_requests.inc()
        try:
            if file.size is not None and file.size > settings.STT_MAX_AUDIO_BYTES:
                raise SpeechError(413, "Recording is too large")
            audio = await file.read(settings.STT_MAX_AUDIO_BYTES + 1)
            if not audio:
                raise SpeechError(422, "Recording is empty")
            if len(audio) > settings.STT_MAX_AUDIO_BYTES:
                raise SpeechError(413, "Recording is too large")
            filename, _content_type = _audio_format(audio)

            info = await self._inspect(audio, filename)
            prometheus_metrics.stt_audio_duration_seconds.observe(info.duration_seconds)
            prometheus_metrics.stt_audio_size_bytes.observe(len(audio))
            await _reserve_daily_audio_quota(user_id, organization_id, info.duration_seconds)

            provider_started = time.perf_counter()
            # Only the validated, normalized audio is forwarded to the provider.
            result = await self._provider_transcribe(
                info.normalized_audio, "recording.wav", "audio/wav"
            )
            prometheus_metrics.stt_provider_duration_seconds.observe(
                time.perf_counter() - provider_started
            )
            status = "success"
            return result
        except SpeechError as exc:
            prometheus_metrics.stt_errors_total.labels(kind=str(exc.status_code)).inc()
            raise
        finally:
            prometheus_metrics.stt_requests_total.labels(status=status).inc()
            prometheus_metrics.stt_request_duration_seconds.observe(time.perf_counter() - started)
            prometheus_metrics.stt_active_requests.dec()
