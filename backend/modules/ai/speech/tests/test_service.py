from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from fastapi import UploadFile

from backend.core.config import settings
from backend.modules.ai.speech.media import AudioInfo
from backend.modules.ai.speech.providers.base import SpeechError
from backend.modules.ai.speech.schemas import TranscriptionResponse
from backend.modules.ai.speech.service import SpeechService


@pytest.mark.asyncio
async def test_transcription(monkeypatch):
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    provider = AsyncMock()
    provider.transcribe.return_value = TranscriptionResponse(
        text="hello", provider="test", model="test"
    )
    inspector = AsyncMock(return_value=AudioInfo(1.5, "opus", 1, 48_000))
    content = b"\x1a\x45\xdf\xa3sample"
    file = UploadFile(BytesIO(content), filename="untrusted.txt")
    try:
        result = await SpeechService(provider, inspector).transcribe(file)
        assert result.text == "hello"
        inspector.assert_awaited_once_with(content, "recording.webm")
        provider.transcribe.assert_awaited_once_with(content, "recording.webm", "audio/webm")
    finally:
        await file.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("enabled", "content", "limit", "status"),
    [
        (False, b"sample", 100, 404),
        (True, b"", 100, 422),
        (True, b"too large", 3, 413),
        (True, b"not audio", 100, 415),
    ],
)
async def test_reject_before_provider(monkeypatch, enabled, content, limit, status):
    monkeypatch.setattr(settings, "STT_ENABLED", enabled)
    monkeypatch.setattr(settings, "STT_MAX_AUDIO_BYTES", limit)
    provider = AsyncMock()
    file = UploadFile(BytesIO(content), filename="recording.webm")
    try:
        with pytest.raises(SpeechError) as error:
            await SpeechService(provider).transcribe(file)
        assert error.value.status_code == status
        provider.transcribe.assert_not_awaited()
    finally:
        await file.close()
