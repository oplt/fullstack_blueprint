from __future__ import annotations

import httpx
from pydantic import BaseModel, ValidationError

from backend.core.config import settings
from backend.modules.ai.errors import AiErrorKind, AiProviderError, classify_http_status
from backend.modules.ai.providers.common import provider_http_client
from backend.modules.ai.reliability import execute_provider_call
from backend.modules.ai.speech.providers.base import SpeechError
from backend.modules.ai.speech.schemas import TranscriptionResponse

_STATUS_BY_KIND: dict[AiErrorKind, tuple[int, str]] = {
    AiErrorKind.CONFIGURATION: (503, "Speech provider is not configured"),
    AiErrorKind.AUTHENTICATION: (503, "Speech service is temporarily unavailable"),
    AiErrorKind.RATE_LIMIT: (429, "Transcription limit reached"),
    AiErrorKind.TIMEOUT: (504, "Transcription timed out"),
    AiErrorKind.CANCELLED: (499, "Transcription was cancelled"),
    AiErrorKind.INVALID_REQUEST: (422, "Recording could not be processed"),
    AiErrorKind.CIRCUIT_OPEN: (503, "Speech service is temporarily unavailable"),
}


def _speech_error(exc: AiProviderError) -> SpeechError:
    status_code, message = _STATUS_BY_KIND.get(exc.kind, (502, "Speech provider request failed"))
    return SpeechError(status_code, message)


class _ProviderResponse(BaseModel):
    text: str


class OpenAISpeechProvider:
    async def transcribe(
        self, audio: bytes, filename: str, content_type: str
    ) -> TranscriptionResponse:
        if not settings.OPENAI_API_KEY:
            raise SpeechError(503, "Speech provider is not configured")

        async def operation() -> str:
            try:
                response = await provider_http_client(settings.OPENAI_BASE_URL).post(
                    "/audio/transcriptions",
                    headers={"Authorization": f"Bearer {settings.OPENAI_API_KEY}"},
                    data={"model": settings.STT_MODEL, "response_format": "json"},
                    files={"file": (filename, audio, content_type)},
                )
            except httpx.TimeoutException as exc:
                raise AiProviderError(
                    "Speech provider timed out",
                    kind=AiErrorKind.TIMEOUT,
                    provider_key="openai",
                    retryable=False,
                ) from exc
            except httpx.HTTPError as exc:
                raise AiProviderError(
                    "Speech provider transport failed",
                    kind=AiErrorKind.TRANSIENT,
                    provider_key="openai",
                    retryable=False,
                ) from exc

            if response.is_error:
                kind, _ = classify_http_status(response.status_code)
                raise AiProviderError(
                    "Speech provider request failed",
                    kind=kind,
                    provider_key="openai",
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
                    provider_key="openai",
                    retryable=False,
                ) from exc

        try:
            # Transcription is not automatically retried: a request may already
            # have reached the provider before a transport failure was observed.
            text = await execute_provider_call(
                provider_key="openai",
                model=settings.STT_MODEL,
                operation=operation,
                retry_attempts=1,
                queue_timeout_seconds=settings.STT_PROVIDER_QUEUE_TIMEOUT_SECONDS,
            )
        except AiProviderError as exc:
            raise _speech_error(exc) from exc

        return TranscriptionResponse(text=text, provider="openai", model=settings.STT_MODEL)
