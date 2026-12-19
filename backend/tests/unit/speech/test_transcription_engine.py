import asyncio
from io import BytesIO
from threading import BoundedSemaphore
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.core.processing_policy import ProcessingPolicy
from backend.modules.speech import admission, engine
from backend.modules.speech.engine import TranscriptionEngine
from backend.modules.speech.media import AudioInfo
from backend.modules.speech.provider import SpeechError, SpeechErrorKind
from backend.modules.speech.schemas import TranscriptionResponse
from fastapi import UploadFile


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

    monkeypatch.setattr(admission, "acquire_concurrency_lease", acquire)
    monkeypatch.setattr(admission, "release_concurrency_lease", release)
    monkeypatch.setattr(admission, "reserve_audio_quota", reserve)


@pytest.mark.asyncio
@pytest.mark.parametrize("analysis_enabled", [True, False])
async def test_transcription(monkeypatch, analysis_enabled):
    monkeypatch.setattr(settings, "MEETING_ANALYSIS_ENABLED", analysis_enabled)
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
        result = await TranscriptionEngine(provider, inspector).transcribe_upload(
            file, user_id=None, organization_id=None
        )
        assert result.response.text == "hello"
        assert inspector.await_args.args == (content, "recording.webm")
        assert inspector.await_args.kwargs["max_audio_bytes"] > 0
        provider.transcribe.assert_awaited_once_with(normalized, "recording.wav", "audio/wav")
    finally:
        await file.close()


@pytest.mark.asyncio
async def test_silent_meeting_pcm_has_explicit_no_speech_outcome(monkeypatch):
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    provider = AsyncMock()
    provider.transcribe.return_value = TranscriptionResponse(
        text="hallucinated", provider="test", model="test"
    )

    with pytest.raises(SpeechError) as error:
        await TranscriptionEngine(provider).transcribe_pcm_windows(
            [(b"\x00\x00" * 16_000, 0)],
            total_duration_seconds=1.0,
            user_id=None,
            organization_id=None,
        )

    assert error.value.kind is SpeechErrorKind.NO_SPEECH
    provider.transcribe.assert_not_awaited()


@pytest.mark.asyncio
async def test_empty_provider_result_has_explicit_no_speech_outcome(monkeypatch):
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    provider = AsyncMock()
    provider.transcribe.return_value = TranscriptionResponse(text="", provider="test", model="test")

    with pytest.raises(SpeechError) as error:
        await TranscriptionEngine(provider).transcribe_pcm_windows(
            [(b"\x01\x00" * 16_000, 0)],
            total_duration_seconds=1.0,
            user_id=None,
            organization_id=None,
        )

    assert error.value.kind is SpeechErrorKind.NO_SPEECH
    provider.transcribe.assert_awaited_once()


@pytest.mark.asyncio
async def test_short_non_silent_window_reaches_provider(monkeypatch):
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    provider = AsyncMock()
    provider.transcribe.return_value = TranscriptionResponse(
        text="hello", provider="test", model="test"
    )

    result = await TranscriptionEngine(provider).transcribe_pcm_windows(
        [(b"\x01\x00" * 160, 0)],
        total_duration_seconds=0.01,
        user_id=None,
        organization_id=None,
    )

    assert result.response.text == "hello"
    provider.transcribe.assert_awaited_once()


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
            await TranscriptionEngine(provider).transcribe_upload(
                file, user_id=None, organization_id=None
            )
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

    monkeypatch.setattr(admission, "reserve_audio_quota", fake_reserve)
    provider = AsyncMock()
    inspector = AsyncMock(return_value=AudioInfo(2.0, "opus", 1, 48_000, b"wav"))
    file = UploadFile(BytesIO(b"\x1a\x45\xdf\xa3sample"), filename="recording.webm")
    try:
        with pytest.raises(SpeechError) as error:
            await TranscriptionEngine(provider, inspector).transcribe_upload(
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
    admission._PROVIDER_CAPACITY.acquire(blocking=False)
    provider = AsyncMock()
    inspector = AsyncMock(return_value=AudioInfo(1.0, "opus", 1, 48_000, b"wav"))
    file = UploadFile(BytesIO(b"\x1a\x45\xdf\xa3sample"), filename="recording.webm")
    try:
        with pytest.raises(SpeechError) as error:
            await TranscriptionEngine(provider, inspector).transcribe_upload(
                file, user_id=None, organization_id=None
            )
        assert error.value.status_code == 503
        provider.transcribe.assert_not_awaited()
    finally:
        admission._PROVIDER_CAPACITY.release()
        await file.close()


@pytest.mark.asyncio
async def test_denied_quota_retry_cannot_skip_reservation(monkeypatch):
    redis = AsyncMock()
    redis.set.side_effect = [True, False]
    monkeypatch.setattr(admission, "get_redis_client", lambda: redis)
    reserve = AsyncMock(return_value=False)
    monkeypatch.setattr(admission, "reserve_audio_quota", reserve)
    for _ in range(2):
        with pytest.raises(SpeechError, match="Daily transcription limit"):
            await admission.reserve_speech_quota(
                user_id="user",
                organization_id="org",
                duration_seconds=10,
                mode="meeting",
                operation_id="same-request",
            )
    assert reserve.await_count == 2


@pytest.mark.asyncio
async def test_cancelling_distributed_admission_releases_process_capacity(monkeypatch):

    capacity = BoundedSemaphore(1)
    waiting = asyncio.Event()

    async def blocked(*_args):
        waiting.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(admission, "acquire_concurrency_lease", blocked)
    task = asyncio.create_task(
        admission.acquire_slot(
            capacity,
            key="test",
            limit=1,
            queue_timeout=1,
        )
    )
    await waiting.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert capacity.acquire(blocking=False)


@pytest.mark.asyncio
async def test_window_policy_tightening_stops_further_remote_audio(monkeypatch):
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    monkeypatch.setattr(settings, "PROCESSING_POLICY", "cloud_allowed")
    monkeypatch.setattr(engine, "stt_engine_is_remote", lambda: True)
    provider = AsyncMock()
    provider.transcribe.return_value = TranscriptionResponse(
        text="first", provider="remote", model="test"
    )
    refresh = AsyncMock(side_effect=[ProcessingPolicy.CLOUD_ALLOWED, ProcessingPolicy.LOCAL_ONLY])
    with pytest.raises(SpeechError, match="local_only"):
        await TranscriptionEngine(provider).transcribe_pcm_windows(
            [(b"\1\0", 0), (b"\1\0", 1000)],
            total_duration_seconds=2,
            user_id="user",
            organization_id="org",
            refresh_policy=refresh,
        )
    assert refresh.await_count == 2
    provider.transcribe.assert_awaited_once()


@pytest.mark.asyncio
async def test_window_word_timestamps_use_recording_offset(monkeypatch):
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    provider = AsyncMock()
    provider.transcribe.return_value = TranscriptionResponse(
        text="hello",
        provider="test",
        model="test",
        segments=[
            {
                "text": "hello",
                "start_ms": 0,
                "end_ms": 100,
                "words": [{"text": "hello", "start_ms": 10, "end_ms": 90}],
            }
        ],
    )
    result = await TranscriptionEngine(provider).transcribe_pcm_windows(
        [(b"\1\0" * 1600, 1000)],
        total_duration_seconds=2,
        user_id=None,
        organization_id=None,
    )
    word = result.response.segments[0].words[0]
    assert (word.start_ms, word.end_ms) == (1010, 1090)
