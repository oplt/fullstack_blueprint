"""Speech provider adapters.

Two execution engines are supported and configured independently:

* ``faster_whisper`` uses a process-local, bounded native worker pool.
* ``http`` calls an OpenAI-compatible transcription endpoint.

The HTTP engine reads ``STT_HTTP_PROVIDER``/``STT_HTTP_MODEL`` while the local
engine reads ``STT_LOCAL_*``. This keeps a cloud model from accidentally
selecting a local model (or the reverse).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from enum import StrEnum
from functools import lru_cache, partial
from io import BytesIO
from threading import BoundedSemaphore
from typing import TYPE_CHECKING, Any, Protocol

import httpx
from pydantic import BaseModel, Field, ValidationError

from backend.core.config import settings
from backend.modules.ai.errors import AiErrorKind, AiProviderError, classify_http_status
from backend.modules.ai.providers.common import provider_http_client
from backend.modules.ai.reliability import execute_provider_call
from backend.modules.speech.schemas import (
    TranscriptionResponse,
    TranscriptionSegment,
    TranscriptionWord,
)

if TYPE_CHECKING:
    import numpy as np
    from faster_whisper import WhisperModel

logger = logging.getLogger(__name__)


class SpeechErrorKind(StrEnum):
    """Stable provider-independent failure classification."""

    CONFIGURATION = "configuration"
    AUTHENTICATION = "authentication"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    INVALID_REQUEST = "invalid_request"
    NO_SPEECH = "no_speech"
    PROVIDER = "provider"
    UNAVAILABLE = "unavailable"


_STATUS_BY_KIND: dict[AiErrorKind, tuple[int, str, SpeechErrorKind]] = {
    AiErrorKind.CONFIGURATION: (
        503,
        "Speech provider is not configured",
        SpeechErrorKind.CONFIGURATION,
    ),
    AiErrorKind.AUTHENTICATION: (
        503,
        "Speech service is temporarily unavailable",
        SpeechErrorKind.AUTHENTICATION,
    ),
    AiErrorKind.RATE_LIMIT: (429, "Transcription limit reached", SpeechErrorKind.RATE_LIMIT),
    AiErrorKind.TIMEOUT: (504, "Transcription timed out", SpeechErrorKind.TIMEOUT),
    AiErrorKind.CANCELLED: (499, "Transcription was cancelled", SpeechErrorKind.CANCELLED),
    AiErrorKind.INVALID_REQUEST: (
        422,
        "Recording could not be processed",
        SpeechErrorKind.INVALID_REQUEST,
    ),
    AiErrorKind.CIRCUIT_OPEN: (
        503,
        "Speech service is temporarily unavailable",
        SpeechErrorKind.UNAVAILABLE,
    ),
}


class SpeechError(Exception):
    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        kind: SpeechErrorKind = SpeechErrorKind.PROVIDER,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.kind = kind


class SpeechProvider(Protocol):
    async def transcribe(
        self,
        audio: bytes,
        filename: str,
        content_type: str,
        *,
        pcm: bytes | None = None,
    ) -> TranscriptionResponse: ...


def _speech_error(exc: AiProviderError) -> SpeechError:
    status_code, message, kind = _STATUS_BY_KIND.get(
        exc.kind, (502, "Speech provider request failed", SpeechErrorKind.PROVIDER)
    )
    return SpeechError(status_code, message, kind=kind)


class _HttpSegment(BaseModel):
    start: float | None = None
    end: float | None = None
    text: str = ""
    id: int | None = None
    avg_logprob: float | None = None
    no_speech_prob: float | None = None
    speaker: str | None = None


class _HttpResponse(BaseModel):
    text: str
    language: str | None = None
    duration: float | None = None
    segments: list[_HttpSegment] = Field(default_factory=list)


def _ms(seconds: float | None) -> int:
    if seconds is None:
        return 0
    return max(0, round(seconds * 1000))


def provider_capabilities() -> dict[str, bool]:
    engine = settings.stt_engine
    return {
        "batch": True,
        "live": engine == "faster_whisper" or settings.STT_HTTP_SUPPORTS_LIVE,
        "segment_timestamps": True,
        "word_timestamps": engine == "faster_whisper" or settings.STT_HTTP_VERBOSE_JSON,
        "language_hint": True,
        "diarization": False,
    }


def live_supported() -> bool:
    return provider_capabilities()["live"]


def _http_wants_verbose() -> bool:
    if not settings.STT_HTTP_VERBOSE_JSON:
        return False
    model = settings.stt_http_model.lower()
    # gpt-transcribe/gpt-live-transcribe only emit plain text/json.
    return "gpt-transcribe" not in model and "gpt-live-transcribe" not in model


def _parse_http_payload(payload: bytes, provider: str, model: str) -> TranscriptionResponse:
    try:
        parsed = _HttpResponse.model_validate_json(payload)
    except ValidationError as exc:
        raise AiProviderError(
            "Speech provider returned an invalid response",
            kind=AiErrorKind.PROVIDER,
            provider_key=provider,
            retryable=False,
        ) from exc
    segments = [
        TranscriptionSegment(
            id=str(segment.id) if segment.id is not None else None,
            text=segment.text.strip(),
            start_ms=_ms(segment.start),
            end_ms=_ms(segment.end),
            speaker_id=segment.speaker,
            language=parsed.language,
            avg_logprob=segment.avg_logprob,
            no_speech_probability=segment.no_speech_prob,
        )
        for segment in parsed.segments
        if segment.text.strip()
    ]
    return TranscriptionResponse(
        text=parsed.text.strip(),
        provider=provider,
        model=model,
        language=parsed.language,
        duration_ms=_ms(parsed.duration),
        segments=segments,
    )


_HTTP_BAD_REQUEST = 400


def _http_target() -> tuple[str, str, str, str]:
    """Return validated provider, model, base URL and credential."""
    provider = settings.stt_http_provider
    model = settings.stt_http_model
    base_url = settings.STT_BASE_URL.strip()
    api_key = settings.STT_API_KEY.get_secret_value()
    if not base_url or not model or (provider == "openai" and not api_key):
        raise SpeechError(
            503, "Speech provider is not configured", kind=SpeechErrorKind.CONFIGURATION
        )
    try:
        url = httpx.URL(base_url)
    except (httpx.InvalidURL, ValueError) as exc:
        raise SpeechError(
            503, "Speech provider is not configured", kind=SpeechErrorKind.CONFIGURATION
        ) from exc
    if url.scheme not in {"http", "https"} or not url.host or url.username or url.password:
        raise SpeechError(
            503, "Speech provider is not configured", kind=SpeechErrorKind.CONFIGURATION
        )
    return provider, model, base_url, api_key


async def _transcribe_http(audio: bytes, filename: str, content_type: str) -> TranscriptionResponse:
    provider, model, base_url, api_key = _http_target()
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    timeout = settings.AI_REQUEST_TIMEOUT_SECONDS
    prefer_verbose = _http_wants_verbose()

    async def post(response_format: str) -> httpx.Response:
        try:
            return await provider_http_client(base_url).post(
                "/audio/transcriptions",
                headers=headers,
                data={
                    "model": model,
                    "response_format": response_format,
                    **(
                        {"language": settings.STT_LANGUAGE}
                        if settings.STT_LANGUAGE and settings.STT_LANGUAGE.lower() != "auto"
                        else {}
                    ),
                },
                files={"file": (filename, audio, content_type)},
                timeout=httpx.Timeout(timeout),
            )
        except httpx.TimeoutException as exc:
            raise AiProviderError(
                "Speech provider timed out",
                kind=AiErrorKind.TIMEOUT,
                provider_key=provider,
                retryable=False,
            ) from exc
        except httpx.HTTPError as exc:
            raise AiProviderError(
                "Speech provider transport failed",
                kind=AiErrorKind.TRANSIENT,
                provider_key=provider,
                retryable=False,
            ) from exc

    async def operation() -> TranscriptionResponse:
        response = await post("verbose_json" if prefer_verbose else "json")
        if response.is_error:
            kind, _ = classify_http_status(response.status_code)
            raise AiProviderError(
                "Speech provider request failed",
                kind=kind,
                provider_key=provider,
                status_code=response.status_code,
                provider_request_id=response.headers.get("x-request-id"),
                retryable=False,
            )
        return _parse_http_payload(response.content, provider, model)

    try:
        # Do not retry potentially billable transcription requests automatically.
        return await execute_provider_call(
            provider_key=provider,
            model=model,
            operation=operation,
            timeout_seconds=timeout,
            retry_attempts=1,
            queue_timeout_seconds=settings.STT_PROVIDER_QUEUE_TIMEOUT_SECONDS,
        )
    except AiProviderError as exc:
        raise _speech_error(exc) from exc


def local_worker_count() -> int:
    """Number of concurrent native local inference workers in this process."""
    return max(1, int(settings.STT_LOCAL_WORKERS))


# The executor size and its admission semaphore are intentionally derived from
# the same setting so the service-level and provider-level limits cannot drift.
_executor = ThreadPoolExecutor(max_workers=local_worker_count(), thread_name_prefix="speech-local")
_local_slot = BoundedSemaphore(local_worker_count())


def shutdown_local_executor() -> None:
    """Stop accepting native jobs during application shutdown."""
    _executor.shutdown(wait=False, cancel_futures=False)


@lru_cache(maxsize=4)
def _load_whisper(model: str, device: str, compute_type: str, cpu_threads: int) -> WhisperModel:
    from faster_whisper import WhisperModel  # noqa: PLC0415 - optional heavy import

    kwargs = {
        "device": device,
        "compute_type": compute_type,
        "cpu_threads": cpu_threads,
    }
    if not settings.STT_LOCAL_FILES_ONLY:
        try:
            # A cached snapshot satisfies the pinned model without any network
            # access. Only fall back to the Hub when no local files exist.
            return WhisperModel(model, **kwargs, local_files_only=True)
        except Exception as exc:
            logger.debug(
                "Local speech model not fully cached; falling back to download: %s",
                type(exc).__name__,
            )
    return WhisperModel(model, **kwargs, local_files_only=settings.STT_LOCAL_FILES_ONLY)


def _local_model() -> WhisperModel:
    try:
        return _load_whisper(
            settings.STT_LOCAL_MODEL,
            settings.STT_LOCAL_DEVICE,
            settings.STT_LOCAL_COMPUTE_TYPE,
            settings.STT_CPU_THREADS,
        )
    except Exception as exc:
        # Do not expose model paths, credentials or provider diagnostics to clients.
        logger.warning("Local speech model initialization failed: %s", type(exc).__name__)
        raise SpeechError(
            503, "Local speech model is unavailable", kind=SpeechErrorKind.UNAVAILABLE
        ) from exc


def _pcm_samples(pcm: bytes) -> np.ndarray:
    import numpy as np  # noqa: PLC0415 - optional heavy import

    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def _local_language() -> str | None:
    language = settings.STT_LANGUAGE.strip()
    return None if not language or language.lower() == "auto" else language


def _word_records(segment: object) -> list[TranscriptionWord]:
    words = getattr(segment, "words", None) or ()
    return [
        TranscriptionWord(
            text=str(getattr(word, "word", "")).strip(),
            start_ms=_ms(getattr(word, "start", 0.0)),
            end_ms=_ms(getattr(word, "end", 0.0)),
            probability=getattr(word, "probability", None),
        )
        for word in words
        if str(getattr(word, "word", "")).strip()
    ]


def _transcribe_local(audio: bytes, pcm: bytes | None = None) -> TranscriptionResponse:
    """Run one native inference. The validated PCM is passed directly so
    faster-whisper does not decode the same audio a second time."""
    model = _local_model()
    source = _pcm_samples(pcm) if pcm else BytesIO(audio)
    try:
        # faster-whisper is lazy: inference continues while iterating segments.
        segments, info = model.transcribe(
            source,
            language=_local_language(),
            vad_filter=settings.STT_VAD_ENABLED,
            beam_size=settings.STT_BEAM_SIZE,
            word_timestamps=settings.STT_WORD_TIMESTAMPS,
        )
        transcript_segments: list[TranscriptionSegment] = []
        for index, segment in enumerate(segments):
            text = segment.text.strip()
            if not text:
                continue
            transcript_segments.append(
                TranscriptionSegment(
                    id=f"seg_{index:04d}",
                    text=text,
                    start_ms=_ms(getattr(segment, "start", 0.0)),
                    end_ms=_ms(getattr(segment, "end", 0.0)),
                    language=getattr(info, "language", None),
                    avg_logprob=getattr(segment, "avg_logprob", None),
                    no_speech_probability=getattr(segment, "no_speech_prob", None),
                    words=_word_records(segment) if settings.STT_WORD_TIMESTAMPS else [],
                )
            )
    except SpeechError:
        raise
    except Exception as exc:
        logger.warning("Local speech inference failed: %s", type(exc).__name__)
        raise SpeechError(
            502, "Local speech transcription failed", kind=SpeechErrorKind.PROVIDER
        ) from exc

    return TranscriptionResponse(
        text=" ".join(segment.text for segment in transcript_segments).strip(),
        provider="faster_whisper",
        model=settings.STT_LOCAL_MODEL,
        language=getattr(info, "language", None),
        language_probability=getattr(info, "language_probability", None),
        duration_ms=_ms(getattr(info, "duration", None)),
        segments=transcript_segments,
    )


def _observe_future(future: asyncio.Future[Any]) -> None:
    # A caller may already have timed out or disconnected. Retrieve exceptions
    # from the orphaned asyncio wrapper to prevent unhandled-future warnings.
    if not future.cancelled():
        future.exception()


async def _run_local[T](operation: Callable[[], T]) -> T:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + settings.STT_PROVIDER_QUEUE_TIMEOUT_SECONDS

    # Never enqueue native work behind an already-running inference. Admission
    # is bounded and uses a thread-safe slot shared across event loops.
    while not _local_slot.acquire(blocking=False):
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise SpeechError(503, "Speech service is busy", kind=SpeechErrorKind.UNAVAILABLE)
        await asyncio.sleep(min(0.05, remaining))

    try:
        native_future = _executor.submit(operation)
    except BaseException:
        _local_slot.release()
        raise

    # Release only after native work (including lazy segment iteration) ends.
    native_future.add_done_callback(lambda _: _local_slot.release())
    future: Future[T] = native_future
    wrapped = asyncio.wrap_future(future, loop=loop)
    wrapped.add_done_callback(_observe_future)

    try:
        async with asyncio.timeout(settings.AI_REQUEST_TIMEOUT_SECONDS):
            return await asyncio.shield(wrapped)
    except TimeoutError as exc:
        # A timeout bounds the caller's wait, not CTranslate2's native runtime.
        # The underlying operation retains its slot until it actually completes.
        raise SpeechError(504, "Transcription timed out", kind=SpeechErrorKind.TIMEOUT) from exc


class ConfigurableSpeechProvider:
    async def warmup(self) -> None:
        """Preload the local model before the first request.

        Loading can legitimately take longer than an inference deadline, so a
        dedicated preload timeout is used instead of the request timeout. The
        model cache ensures this converges to a single load per process.
        """
        if not settings.STT_ENABLED or settings.stt_engine != "faster_whisper":
            return
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(_executor, _local_model)
        try:
            async with asyncio.timeout(settings.STT_PRELOAD_TIMEOUT_SECONDS):
                await future
        except TimeoutError as exc:
            raise SpeechError(
                503,
                "Local speech model warmup timed out",
                kind=SpeechErrorKind.UNAVAILABLE,
            ) from exc

    async def transcribe(
        self,
        audio: bytes,
        filename: str,
        content_type: str,
        *,
        pcm: bytes | None = None,
    ) -> TranscriptionResponse:
        engine = settings.stt_engine
        match engine:
            case "faster_whisper":
                result = await _run_local(partial(_transcribe_local, audio, pcm))
            case "http":
                # The URL must implement the OpenAI-compatible transcription
                # endpoint. A chat-compatible endpoint alone is insufficient.
                result = await _transcribe_http(audio, filename, content_type)
            case _:
                raise SpeechError(
                    503,
                    "Unsupported speech provider",
                    kind=SpeechErrorKind.CONFIGURATION,
                )

        return result
