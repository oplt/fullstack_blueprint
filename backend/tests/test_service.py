import asyncio
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from fastapi import UploadFile

from backend.core.config import settings
from backend.modules.ai.speech import service as service_module
from backend.modules.ai.speech.media import AudioInfo
from backend.modules.ai.speech.provider import SpeechError
from backend.modules.ai.speech.schemas import TranscriptionResponse
from backend.modules.ai.speech.service import SpeechService


@pytest.fixture(autouse=True)
def _admission(monkeypatch):
    monkeypatch.setattr(settings, "STT_PERSIST_RECORDINGS", False)
    monkeypatch.setattr(settings, "STT_DAILY_AUDIO_SECONDS_PER_USER", 0)
    monkeypatch.setattr(settings, "STT_DAILY_AUDIO_SECONDS_PER_ORGANIZATION", 0)
    monkeypatch.setattr(settings, "STT_DICTATION_DAILY_AUDIO_SECONDS_PER_USER", 0)

    async def acquire(*_args, **_kwargs):
        return "lease-1"

    async def release(*_args, **_kwargs):
        return None

    async def reserve(**_kwargs):
        return True

    monkeypatch.setattr("backend.modules.ai.speech.service.acquire_concurrency_lease", acquire)
    monkeypatch.setattr("backend.modules.ai.speech.service.release_concurrency_lease", release)
    monkeypatch.setattr("backend.modules.ai.speech.service.reserve_audio_quota", reserve)


@pytest.mark.asyncio
async def test_transcription(monkeypatch):
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    provider = AsyncMock()
    provider.transcribe.return_value = TranscriptionResponse(
        text="hello", provider="test", model="test"
    )
    normalized = b"normalized-wav"
    inspector = AsyncMock(return_value=AudioInfo(1.5, "opus", 1, 48_000, normalized))
    content = b"\x1a\x45\xdf\xa3sample"
    file = UploadFile(BytesIO(content), filename="untrusted.txt")
    try:
        result = await SpeechService(provider, inspector).transcribe(file)
        assert result.text == "hello"
        inspector.assert_awaited_once_with(content, "recording.webm")
        provider.transcribe.assert_awaited_once_with(normalized, "recording.wav", "audio/wav")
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


@pytest.mark.asyncio
async def test_organization_daily_quota_is_enforced(monkeypatch):
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    monkeypatch.setattr(settings, "STT_DAILY_AUDIO_SECONDS_PER_USER", 10)
    monkeypatch.setattr(settings, "STT_DAILY_AUDIO_SECONDS_PER_ORGANIZATION", 5)
    captured: dict[str, object] = {}

    async def fake_reserve(**kwargs):
        captured.update(kwargs)
        return False

    monkeypatch.setattr("backend.modules.ai.speech.service.reserve_audio_quota", fake_reserve)
    provider = AsyncMock()
    inspector = AsyncMock(return_value=AudioInfo(2.0, "opus", 1, 48_000, b"wav"))
    file = UploadFile(BytesIO(b"\x1a\x45\xdf\xa3sample"), filename="recording.webm")
    try:
        with pytest.raises(SpeechError) as error:
            await SpeechService(provider, inspector).transcribe(
                file, user_id="user-1", organization_id="org-1"
            )
        assert error.value.status_code == 429
        assert captured["user_key"] is not None
        assert ":org:org-1" in str(captured["org_key"])
        assert captured["org_limit"] == 5
        provider.transcribe.assert_not_awaited()
    finally:
        await file.close()


@pytest.mark.asyncio
async def test_provider_queue_wait_is_bounded(monkeypatch):
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    monkeypatch.setattr(settings, "STT_PROVIDER_QUEUE_TIMEOUT_SECONDS", 0.01)

    async def slow_acquire():
        await asyncio.sleep(1)

    monkeypatch.setattr(service_module._concurrency, "acquire", slow_acquire)
    provider = AsyncMock()
    inspector = AsyncMock(return_value=AudioInfo(1.0, "opus", 1, 48_000, b"wav"))
    file = UploadFile(BytesIO(b"\x1a\x45\xdf\xa3sample"), filename="recording.webm")
    try:
        with pytest.raises(SpeechError) as error:
            await SpeechService(provider, inspector).transcribe(file)
        assert error.value.status_code == 503
        provider.transcribe.assert_not_awaited()
    finally:
        await file.close()
