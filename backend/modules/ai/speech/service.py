from __future__ import annotations

import math
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from fastapi import UploadFile

from backend.core.config import settings
from backend.core.observability import prometheus_metrics
from backend.core.rate_limit import increment_rate_limit_amount
from backend.modules.ai.reliability import ProviderConcurrency
from backend.modules.ai.speech.media import AudioInfo, inspect_audio
from backend.modules.ai.speech.providers.base import SpeechError, SpeechProvider
from backend.modules.ai.speech.providers.openai import OpenAISpeechProvider
from backend.modules.ai.speech.schemas import TranscriptionResponse

# Browser recording containers. These signatures are a prefilter, not a media decoder.
_WEBM = b"\x1a\x45\xdf\xa3"
_DAILY_QUOTA_WINDOW_SECONDS = 86_400

Inspector = Callable[[bytes, str], Awaitable[AudioInfo]]
_concurrency = ProviderConcurrency(settings.STT_MAX_CONCURRENT_REQUESTS)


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


async def _enforce_daily_audio_quota(user_id: str | None, duration_seconds: float) -> None:
    limit = settings.STT_DAILY_AUDIO_SECONDS_PER_USER
    if limit <= 0 or user_id is None:
        return
    day = datetime.now(UTC).date().isoformat()
    used = await increment_rate_limit_amount(
        f"rate_limit:stt:audio:{user_id}:{day}",
        max(1, math.ceil(duration_seconds)),
        _DAILY_QUOTA_WINDOW_SECONDS,
    )
    if used > limit:
        raise SpeechError(429, "Daily transcription limit reached")


class SpeechService:
    def __init__(
        self,
        provider: SpeechProvider | None = None,
        inspector: Inspector | None = None,
    ) -> None:
        self.provider = provider if provider is not None else OpenAISpeechProvider()
        self.inspector = inspector if inspector is not None else inspect_audio

    async def transcribe(
        self, file: UploadFile, *, user_id: str | None = None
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
            filename, content_type = _audio_format(audio)

            info = await self.inspector(audio, filename)
            prometheus_metrics.stt_audio_duration_seconds.observe(info.duration_seconds)
            prometheus_metrics.stt_audio_size_bytes.observe(len(audio))
            await _enforce_daily_audio_quota(user_id, info.duration_seconds)

            provider_started = time.perf_counter()
            result = await _concurrency.run(
                lambda: self.provider.transcribe(audio, filename, content_type)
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
