from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from io import BytesIO
from typing import TYPE_CHECKING, Protocol

import httpx
from pydantic import BaseModel, ValidationError

from backend.core.config import settings
from backend.modules.ai.errors import AiErrorKind, AiProviderError, classify_http_status
from backend.modules.ai.providers.common import provider_http_client
from backend.modules.ai.reliability import execute_provider_call
from backend.modules.ai.speech.schemas import TranscriptionResponse

if TYPE_CHECKING:
    from faster_whisper import WhisperModel

_STATUS_BY_KIND: dict[AiErrorKind, tuple[int, str]] = {
    AiErrorKind.CONFIGURATION: (503, "Speech provider is not configured"),
    AiErrorKind.AUTHENTICATION: (503, "Speech service is temporarily unavailable"),
    AiErrorKind.RATE_LIMIT: (429, "Transcription limit reached"),
    AiErrorKind.TIMEOUT: (504, "Transcription timed out"),
    AiErrorKind.CANCELLED: (499, "Transcription was cancelled"),
    AiErrorKind.INVALID_REQUEST: (422, "Recording could not be processed"),
    AiErrorKind.CIRCUIT_OPEN: (503, "Speech service is temporarily unavailable"),
}


class SpeechError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class SpeechProvider(Protocol):
    async def transcribe(
        self, audio: bytes, filename: str, content_type: str
    ) -> TranscriptionResponse: ...


def _speech_error(exc: AiProviderError) -> SpeechError:
    status_code, message = _STATUS_BY_KIND.get(exc.kind, (502, "Speech provider request failed"))
    return SpeechError(status_code, message)


class _ProviderResponse(BaseModel):
    text: str


async def _transcribe_http(audio: bytes, filename: str, content_type: str) -> str:
    api_key = settings.STT_API_KEY.get_secret_value()
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    if not settings.STT_BASE_URL:
        raise SpeechError(503, "Speech provider is not configured")
    if settings.STT_PROVIDER == "openai" and not api_key:
        raise SpeechError(503, "Speech provider is not configured")

    async def operation() -> str:
        try:
            response = await provider_http_client(settings.STT_BASE_URL).post(
                "/audio/transcriptions",
                headers=headers,
                data={"model": settings.STT_MODEL, "response_format": "json"},
                files={"file": (filename, audio, content_type)},
            )
        except httpx.TimeoutException as exc:
            raise AiProviderError(
                "Speech provider timed out",
                kind=AiErrorKind.TIMEOUT,
                provider_key=settings.STT_PROVIDER,
                retryable=False,
            ) from exc
        except httpx.HTTPError as exc:
            raise AiProviderError(
                "Speech provider transport failed",
                kind=AiErrorKind.TRANSIENT,
                provider_key=settings.STT_PROVIDER,
                retryable=False,
            ) from exc

        if response.is_error:
            kind, _ = classify_http_status(response.status_code)
            raise AiProviderError(
                "Speech provider request failed",
                kind=kind,
                provider_key=settings.STT_PROVIDER,
                status_code=response.status_code,
                provider_request_id=response.headers.get("x-request-id"),
                retryable=False,
            )
        try:
            return _ProviderResponse.model_validate_json(response.content).text.strip()
        except ValidationError as exc:
            raise AiProviderError(
                "Speech provider returned an invalid response",
                kind=AiErrorKind.PROVIDER,
                provider_key=settings.STT_PROVIDER,
                retryable=False,
            ) from exc

    try:
        # Avoid automatic retries of potentially billable transcription requests.
        return await execute_provider_call(
            provider_key=settings.STT_PROVIDER,
            model=settings.STT_MODEL,
            operation=operation,
            retry_attempts=1,
            queue_timeout_seconds=settings.STT_PROVIDER_QUEUE_TIMEOUT_SECONDS,
        )
    except AiProviderError as exc:
        raise _speech_error(exc) from exc


_executor = ThreadPoolExecutor(max_workers=1)


@lru_cache(maxsize=1)
def _load_whisper(model: str, device: str, compute_type: str) -> WhisperModel:
    from faster_whisper import WhisperModel

    return WhisperModel(model, device=device, compute_type=compute_type)


def _transcribe_local(audio: bytes) -> str:
    segments, _ = _load_whisper(
        settings.STT_MODEL, settings.STT_DEVICE, settings.STT_COMPUTE_TYPE
    ).transcribe(BytesIO(audio), vad_filter=True, beam_size=3)
    return " ".join(segment.text.strip() for segment in segments)


class ConfigurableSpeechProvider:
    async def transcribe(
        self, audio: bytes, filename: str, content_type: str
    ) -> TranscriptionResponse:
        match settings.STT_ENGINE:
            case "faster_whisper":
                text = await asyncio.get_running_loop().run_in_executor(
                    _executor, _transcribe_local, audio
                )
            case "http":
                text = await _transcribe_http(audio, filename, content_type)
            case _:
                raise SpeechError(503, "Unsupported speech engine")

        return TranscriptionResponse(
            text=text.strip(), provider=settings.STT_PROVIDER, model=settings.STT_MODEL
        )
