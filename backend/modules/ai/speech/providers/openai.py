import asyncio
from http import HTTPStatus

import httpx
from pydantic import BaseModel, ValidationError

from backend.core.config import settings
from backend.modules.ai.speech.providers.base import SpeechError
from backend.modules.ai.speech.schemas import TranscriptionResponse


class _ProviderResponse(BaseModel):
    text: str


class OpenAISpeechProvider:
    async def transcribe(
        self, audio: bytes, filename: str, content_type: str
    ) -> TranscriptionResponse:
        if not settings.OPENAI_API_KEY:
            raise SpeechError(503, "Speech provider is not configured")
        try:
            async with (
                asyncio.timeout(settings.AI_REQUEST_TIMEOUT_SECONDS),
                httpx.AsyncClient(timeout=settings.AI_REQUEST_TIMEOUT_SECONDS) as client,
            ):
                response = await client.post(
                    f"{settings.OPENAI_BASE_URL.rstrip('/')}/audio/transcriptions",
                    headers={"Authorization": f"Bearer {settings.OPENAI_API_KEY}"},
                    data={"model": settings.STT_MODEL, "response_format": "json"},
                    files={"file": (filename, audio, content_type)},
                )
                response.raise_for_status()
                result = _ProviderResponse.model_validate_json(response.content)
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise SpeechError(504, "Speech provider timed out") from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == HTTPStatus.TOO_MANY_REQUESTS:
                raise SpeechError(429, "Speech provider rate limit reached") from exc
            if exc.response.status_code in (
                HTTPStatus.BAD_REQUEST, HTTPStatus.UNPROCESSABLE_ENTITY
            ):
                raise SpeechError(422, "Speech provider could not decode this recording") from exc
            raise SpeechError(502, "Speech provider request failed") from exc
        except (httpx.HTTPError, ValidationError) as exc:
            raise SpeechError(502, "Speech provider returned an invalid response") from exc
        return TranscriptionResponse(
            text=result.text.strip(), provider="openai", model=settings.STT_MODEL
        )
