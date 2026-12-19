"""Canonical speech validation, admission and provider execution.

There is exactly one transcription pipeline. Both the compatibility endpoint and
the durable recording service call this engine; neither reimplements media
validation, quotas, concurrency or provider invocation.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
import wave
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from fastapi import UploadFile

from backend.core.config import settings
from backend.core.observability import prometheus_metrics
from backend.core.processing_policy import (
    PolicyViolation,
    ProcessingPolicy,
    current_policy,
    ensure_audio_allowed,
    stt_engine_is_remote,
    use_policy,
)
from backend.modules.speech import admission
from backend.modules.speech.config import SpeechModeLimits, mode_limits, normalize_mode
from backend.modules.speech.media import AudioInfo, inspect_audio
from backend.modules.speech.provider import (
    ConfigurableSpeechProvider,
    SpeechError,
    SpeechErrorKind,
    SpeechProvider,
)
from backend.modules.speech.schemas import TranscriptionResponse

logger = logging.getLogger(__name__)
_WEBM = b"\x1a\x45\xdf\xa3"
_MP3_SYNC_BYTE = 0xFF
_MP3_SYNC_MASK = 0xE0
_MP3_MIN_BYTES = 2
_INFLIGHT: set[asyncio.Task[Any]] = set()


@dataclass(frozen=True, slots=True)
class EngineResult:
    response: Any
    audio: bytes
    filename: str
    content_type: str
    info: AudioInfo
    limits: SpeechModeLimits


def audio_format(audio: bytes) -> tuple[str, str]:
    """Cheap signature prefilter; FFmpeg remains authoritative."""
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


def execution_timeout() -> float:
    return float(
        getattr(settings, "STT_EXECUTION_TIMEOUT_SECONDS", settings.AI_REQUEST_TIMEOUT_SECONDS)
    )


class TranscriptionEngine:
    def __init__(
        self,
        provider: SpeechProvider | None = None,
        inspector: Any | None = None,
    ) -> None:
        self.provider = provider if provider is not None else ConfigurableSpeechProvider()
        self.inspector = inspector if inspector is not None else inspect_audio

    async def transcribe_upload(
        self,
        file: UploadFile,
        *,
        user_id: str | None,
        organization_id: str | None,
        mode: str = "dictation",
        quota_operation_id: str | None = None,
    ) -> EngineResult:
        normalized = normalize_mode(mode)
        limits = mode_limits(normalized)
        if not settings.STT_ENABLED:
            raise SpeechError(404, "Speech transcription is disabled")
        if file.size is not None and file.size > limits.max_audio_bytes:
            raise SpeechError(413, "Recording is too large")
        audio = await file.read(limits.max_audio_bytes + 1)
        if not audio:
            raise SpeechError(422, "Recording is empty")
        if len(audio) > limits.max_audio_bytes:
            raise SpeechError(413, "Recording is too large")
        filename, content_type = audio_format(audio)
        return await self.transcribe_bytes(
            audio,
            filename,
            content_type,
            user_id=user_id,
            organization_id=organization_id,
            mode=normalized,
            quota_operation_id=quota_operation_id,
        )

    async def transcribe_pcm(
        self,
        pcm: bytes,
        *,
        user_id: str | None,
        organization_id: str | None,
        mode: str = "dictation",
        sample_rate: int = 16_000,
        quota_operation_id: str | None = None,
    ) -> EngineResult:
        """Bounded internal PCM entrypoint for live windows.

        No FFprobe/FFmpeg runs for already validated PCM. The provider receives
        normalized PCM directly; HTTP providers get a WAV wrapper only when
        required.
        """
        normalized = normalize_mode(mode)
        limits = mode_limits(normalized)
        if not settings.STT_ENABLED:
            raise SpeechError(404, "Speech transcription is disabled")
        _ensure_audio_policy()
        if not pcm or len(pcm) % 2:
            raise SpeechError(422, "Invalid PCM audio")
        duration = (len(pcm) // 2) / sample_rate
        if duration > limits.max_duration_seconds:
            raise SpeechError(422, "Audio window is too long")
        wav = _pcm_to_wav(pcm, sample_rate)
        info = AudioInfo(
            duration_seconds=duration,
            codec="pcm_s16le",
            channels=1,
            sample_rate=sample_rate,
            normalized_audio=wav,
            normalized_pcm=pcm,
        )
        started = time.perf_counter()
        prometheus_metrics.stt_active_requests.inc()
        try:
            response = await self._run_admitted(
                info,
                user_id,
                organization_id,
                normalized,
                True,
                quota_operation_id,
            )
            prometheus_metrics.stt_audio_duration_seconds.observe(duration)
            prometheus_metrics.stt_audio_size_bytes.observe(len(pcm))
            return EngineResult(
                response=response,
                audio=wav,
                filename="window.wav",
                content_type="audio/wav",
                info=info,
                limits=limits,
            )
        finally:
            prometheus_metrics.stt_requests_total.labels(status="success").inc()
            prometheus_metrics.stt_request_duration_seconds.observe(time.perf_counter() - started)
            prometheus_metrics.stt_active_requests.dec()

    async def transcribe_pcm_windows(
        self,
        windows: Any,
        *,
        total_duration_seconds: float,
        user_id: str | None,
        organization_id: str | None,
        mode: str = "meeting",
        sample_rate: int = 16_000,
        quota_operation_id: str | None = None,
        refresh_policy: Callable[[], Awaitable[ProcessingPolicy]] | None = None,
    ) -> EngineResult:
        """Recognize bounded PCM windows under one admission/quota reservation."""
        normalized = normalize_mode(mode)
        limits = mode_limits(normalized)
        if not settings.STT_ENABLED:
            raise SpeechError(404, "Speech transcription is disabled")
        _ensure_audio_policy()
        started = time.perf_counter()
        merged_segments = []
        texts: list[str] = []
        provider = ""
        model = ""
        language = None
        valid_windows = 0
        async with admission.request_slot():
            lease = await admission.acquire_provider_lease()
            async with admission.hold_slot(lease):
                if quota_operation_id or user_id:
                    await admission.reserve_speech_quota(
                        user_id=user_id,
                        organization_id=organization_id,
                        duration_seconds=total_duration_seconds,
                        mode=normalized,
                        operation_id=quota_operation_id,
                    )
                for pcm, start_ms in windows:
                    if not pcm or len(pcm) % 2:
                        continue
                    valid_windows += 1
                    if not any(pcm):
                        continue  # Exact digital silence must not reach a hallucinating model.
                    duration = (len(pcm) // 2) / sample_rate
                    info = AudioInfo(
                        duration_seconds=duration,
                        codec="pcm_s16le",
                        channels=1,
                        sample_rate=sample_rate,
                        normalized_audio=_pcm_to_wav(pcm, sample_rate),
                        normalized_pcm=pcm,
                    )
                    policy = await refresh_policy() if refresh_policy else current_policy()
                    with use_policy(policy):
                        response = await self._provider_response(info)
                    provider = response.provider or provider
                    model = response.model or model
                    language = response.language or language
                    if response.text.strip():
                        texts.append(response.text.strip())
                    merged_segments.extend(
                        [
                            segment.model_copy(
                                update={
                                    "start_ms": segment.start_ms + start_ms,
                                    "end_ms": segment.end_ms + start_ms,
                                    "words": [
                                        word.model_copy(
                                            update={
                                                "start_ms": word.start_ms + start_ms,
                                                "end_ms": word.end_ms + start_ms,
                                            }
                                        )
                                        for word in segment.words
                                    ],
                                }
                            )
                            for segment in response.segments
                        ]
                    )
        if valid_windows == 0:
            raise SpeechError(422, "No audio windows were available")
        text = " ".join(texts).strip() or " ".join(
            segment.text.strip() for segment in merged_segments if segment.text.strip()
        )
        if not text:
            raise SpeechError(422, "No speech detected", kind=SpeechErrorKind.NO_SPEECH)
        response = TranscriptionResponse(
            text=text,
            provider=provider or "faster_whisper",
            model=model,
            language=language,
            duration_ms=round(total_duration_seconds * 1000),
            processing_ms=int((time.perf_counter() - started) * 1000),
            segments=merged_segments,
        )
        info = AudioInfo(
            duration_seconds=total_duration_seconds,
            codec="pcm_s16le",
            channels=1,
            sample_rate=sample_rate,
            normalized_audio=b"",
            normalized_pcm=b"",
        )
        return EngineResult(
            response=response,
            audio=b"",
            filename="window.wav",
            content_type="audio/wav",
            info=info,
            limits=limits,
        )

    async def transcribe_bytes(
        self,
        audio: bytes,
        filename: str,
        content_type: str,
        *,
        user_id: str | None,
        organization_id: str | None,
        mode: str = "dictation",
        enforce_quota: bool = True,
        quota_operation_id: str | None = None,
    ) -> EngineResult:
        normalized = normalize_mode(mode)
        limits = mode_limits(normalized)
        if not settings.STT_ENABLED:
            raise SpeechError(404, "Speech transcription is disabled")
        _ensure_audio_policy()
        if not audio:
            raise SpeechError(422, "Recording is empty")
        if len(audio) > limits.max_audio_bytes:
            raise SpeechError(413, "Recording is too large")
        started = time.perf_counter()
        status = "error"
        prometheus_metrics.stt_active_requests.inc()
        try:
            info = await self._inspect(audio, filename, limits)
            prometheus_metrics.stt_audio_duration_seconds.observe(info.duration_seconds)
            prometheus_metrics.stt_audio_size_bytes.observe(len(audio))
            if info.normalized_pcm and not any(info.normalized_pcm):
                raise SpeechError(422, "No speech detected", kind=SpeechErrorKind.NO_SPEECH)
            response = await self._run_admitted(
                info,
                user_id,
                organization_id,
                normalized,
                enforce_quota,
                quota_operation_id,
            )
            if not response.text.strip():
                raise SpeechError(422, "No speech detected", kind=SpeechErrorKind.NO_SPEECH)
            status = "success"
            return EngineResult(
                response=response,
                audio=audio,
                filename=filename,
                content_type=content_type,
                info=info,
                limits=limits,
            )
        except SpeechError as exc:
            prometheus_metrics.stt_errors_total.labels(kind=str(exc.status_code)).inc()
            raise
        except asyncio.CancelledError:
            prometheus_metrics.stt_errors_total.labels(kind="499").inc()
            raise
        finally:
            prometheus_metrics.stt_requests_total.labels(status=status).inc()
            prometheus_metrics.stt_request_duration_seconds.observe(time.perf_counter() - started)
            prometheus_metrics.stt_active_requests.dec()

    async def _inspect(self, audio: bytes, filename: str, limits: SpeechModeLimits) -> AudioInfo:
        async with admission.media_slot():
            try:
                async with asyncio.timeout(2 * settings.STT_MEDIA_INSPECTION_SECONDS + 5):
                    return await self.inspector(
                        audio,
                        filename,
                        max_audio_bytes=limits.max_audio_bytes,
                        max_duration_seconds=limits.max_duration_seconds,
                        max_normalized_bytes=limits.max_normalized_bytes,
                    )
            except TimeoutError as exc:
                raise SpeechError(422, "Recording could not be inspected") from exc

    async def _run_admitted(
        self,
        info: AudioInfo,
        user_id: str | None,
        organization_id: str | None,
        mode: str,
        enforce_quota: bool,
        quota_operation_id: str | None,
    ) -> Any:
        async with admission.request_slot():
            lease = await admission.acquire_provider_lease()
            task = asyncio.create_task(
                self._owned_inference(
                    lease,
                    info,
                    user_id,
                    organization_id,
                    mode,
                    enforce_quota,
                    quota_operation_id,
                )
            )
            _track_task(task)
            try:
                return await asyncio.wait_for(asyncio.shield(task), timeout=execution_timeout())
            except TimeoutError as exc:
                raise SpeechError(
                    504, "Transcription timed out", kind=SpeechErrorKind.TIMEOUT
                ) from exc

    async def _provider_response(self, info: AudioInfo) -> Any:
        _ensure_audio_policy()
        started = time.perf_counter()
        try:
            if info.normalized_pcm:
                response = await self.provider.transcribe(
                    info.normalized_audio,
                    "recording.wav",
                    "audio/wav",
                    pcm=info.normalized_pcm,
                )
            else:
                response = await self.provider.transcribe(
                    info.normalized_audio, "recording.wav", "audio/wav"
                )
            return response.model_copy(
                update={"processing_ms": int((time.perf_counter() - started) * 1000)}
            )
        except SpeechError:
            raise
        except Exception as exc:
            logger.error("Speech provider failed: %s", type(exc).__name__)
            raise SpeechError(
                502, "Speech provider request failed", kind=SpeechErrorKind.PROVIDER
            ) from exc
        finally:
            prometheus_metrics.stt_provider_duration_seconds.observe(time.perf_counter() - started)

    async def _owned_inference(
        self,
        lease: admission.SlotLease,
        info: AudioInfo,
        user_id: str | None,
        organization_id: str | None,
        mode: str,
        enforce_quota: bool,
        quota_operation_id: str | None,
    ) -> Any:
        async with admission.hold_slot(lease):
            if enforce_quota:
                await admission.reserve_speech_quota(
                    user_id=user_id,
                    organization_id=organization_id,
                    duration_seconds=info.duration_seconds,
                    mode=mode,
                    operation_id=quota_operation_id,
                )
            return await self._provider_response(info)


def _ensure_audio_policy() -> None:
    try:
        ensure_audio_allowed(current_policy(), remote=stt_engine_is_remote())
    except PolicyViolation as exc:
        raise SpeechError(409, str(exc), kind=SpeechErrorKind.CONFIGURATION) from exc


def _pcm_to_wav(pcm: bytes, sample_rate: int) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm)
    return output.getvalue()


def _track_task(task: asyncio.Task[Any]) -> None:
    _INFLIGHT.add(task)

    def done(completed: asyncio.Task[Any]) -> None:
        _INFLIGHT.discard(completed)
        if not completed.cancelled():
            completed.exception()

    task.add_done_callback(done)


def shutdown_engine() -> None:
    """Cancel nothing: native work is allowed to finish; just stop admitting."""
    admission.close()
