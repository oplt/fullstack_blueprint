"""Phase 2: persistent recording, transcript and idempotency behavior."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.core.config import settings
from backend.modules.speech import service as service_module
from backend.modules.speech.config import mode_limits
from backend.modules.speech.models import SpeechRecording, SpeechSegment, SpeechTranscript
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.service import SpeechService, _owner_scope, _suffix_for


class _FakeDB:
    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def _recording(**overrides) -> SpeechRecording:
    now = datetime.now(UTC)
    values = {
        "id": "rec-1",
        "user_id": "user-1",
        "organization_id": None,
        "project_id": None,
        "conversation_id": "conv-1",
        "mode": "dictation",
        "source": "microphone",
        "title": "Note",
        "status": "finalized",
        "language": None,
        "duration_ms": None,
        "error_code": None,
        "retention": "standard",
        "metadata_json": {},
        "created_at": now,
        "updated_at": now,
        "deleted_at": None,
    }
    values.update(overrides)
    return SpeechRecording(**values)


def _transcript(**overrides) -> SpeechTranscript:
    now = datetime.now(UTC)
    values = {
        "id": "tr-1",
        "recording_id": "rec-1",
        "version": 1,
        "kind": "original",
        "status": "final",
        "text": "hello",
        "language": "en",
        "provider": "faster_whisper",
        "model": "small",
        "revision": 1,
        "processing_ms": 10,
        "created_by_user_id": None,
        "created_at": now,
    }
    values.update(overrides)
    return SpeechTranscript(**values)


def _segment() -> SpeechSegment:
    return SpeechSegment(
        id="seg-1",
        transcript_id="tr-1",
        sequence=0,
        start_ms=0,
        end_ms=1000,
        text="hello",
        speaker_id=None,
        language="en",
        confidence=0.9,
        words_json=[],
    )


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> SpeechService:
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    monkeypatch.setattr(settings, "STT_DAILY_AUDIO_SECONDS_PER_USER", 0)
    monkeypatch.setattr(settings, "STT_MEETING_DAILY_AUDIO_SECONDS_PER_USER", 0)
    instance = SpeechService(_FakeDB())
    instance.provider = AsyncMock()
    instance.storage = MagicMock(is_configured=True)
    instance.repo = AsyncMock()
    return instance


def test_suffix_and_owner_scope_are_stable() -> None:
    assert _suffix_for("audio/webm;codecs=opus") == "webm"
    assert _suffix_for("audio/mpeg") == "mp3"
    assert _suffix_for("application/octet-stream") == "bin"
    assert _owner_scope(None, "user-1") == _owner_scope(None, "user-1")
    assert _owner_scope("org-1", "user-1") != _owner_scope(None, "user-1")


def test_meeting_limits_are_larger_than_dictation() -> None:
    dictation = mode_limits("dictation")
    meeting = mode_limits("meeting")
    assert meeting.max_duration_seconds > dictation.max_duration_seconds
    assert meeting.max_audio_bytes > dictation.max_audio_bytes


def test_unsupported_mode_is_rejected() -> None:
    with pytest.raises(ValueError):
        mode_limits("podcast")


@pytest.mark.asyncio
async def test_completed_job_is_idempotent(service: SpeechService) -> None:
    job = SimpleNamespace(
        id="job-1",
        recording_id="rec-1",
        status="completed",
        result_json={"transcript_id": "tr-1", "recording_id": "rec-1"},
    )
    service.repo.get_recording.return_value = _recording()
    service.repo.get_or_create_job.return_value = (job, False)
    service.repo.get_job_for_user.return_value = job
    service.repo.get_transcript_for_user.return_value = _transcript()
    service.repo.list_segments.return_value = [_segment()]

    result = await service.transcribe(recording_id="rec-1", user_id="user-1")

    assert result.text == "hello"
    assert result.segments[0].text == "hello"
    service.repo.claim_job.assert_not_awaited()


@pytest.mark.asyncio
async def test_running_job_is_rejected(service: SpeechService) -> None:
    job = SimpleNamespace(
        id="job-1",
        recording_id="rec-1",
        status="running",
        result_json={},
    )
    service.repo.get_recording.return_value = _recording()
    service.repo.get_or_create_job.return_value = (job, False)
    service.repo.get_job_for_user.return_value = job
    service.repo.claim_job.return_value = False

    with pytest.raises(SpeechError) as error:
        await service.transcribe(recording_id="rec-1", user_id="user-1")

    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_missing_recording_is_not_found(service: SpeechService) -> None:
    service.repo.get_recording.return_value = None
    with pytest.raises(SpeechError) as error:
        await service.transcribe(recording_id="missing", user_id="user-1")
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_segment_upload_enforces_total_size(service: SpeechService) -> None:
    service.repo.get_recording.return_value = _recording(mode="dictation", status="recording")
    service.repo.get_asset.return_value = None
    service.repo.reserve_audio_bytes.return_value = False
    with pytest.raises(SpeechError) as error:
        await service.upload_segment(
            recording_id="rec-1",
            user_id="user-1",
            data=b"more",
            content_type="audio/webm",
            sequence=1,
        )
    assert error.value.status_code == 413


@pytest.mark.asyncio
async def test_transcript_edit_creates_new_version(service: SpeechService) -> None:
    service.repo.get_transcript_for_user.return_value = _transcript()
    service.repo.get_recording_unscoped.return_value = _recording()
    service.repo.add_transcript.return_value = _transcript(
        id="tr-2", version=2, kind="user_edit", text="edited", revision=2
    )

    result = await service.update_transcript("tr-1", "user-1", text="edited", language="en")

    assert result.version == 2
    assert result.kind == "user_edit"
    assert result.text == "edited"
    service.repo.add_segments.assert_not_awaited()


def test_transcript_projection_includes_segments() -> None:
    result = SpeechService._transcript(_transcript(), [_segment()])
    assert result.recording_id == "rec-1"
    assert result.segments[0].start_ms == 0


def test_confidential_recording_requires_local_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STT_ENGINE", "http")
    monkeypatch.setattr(settings, "STT_PROVIDER", "faster_whisper")
    with pytest.raises(SpeechError) as error:
        SpeechService._enforce_processing_mode(
            _recording(metadata_json={"processing_mode": "confidential"})
        )
    assert error.value.status_code == 409


def test_private_retention_is_accepted() -> None:
    payload = SimpleNamespace(
        mode="dictation",
        source="microphone",
        title=None,
        project_id=None,
        conversation_id=None,
        retention="private",
        metadata={},
    )
    assert payload.retention == "private"
    # The validation itself is exercised through the router/service; this guards
    # the shared policy constant used there.
    assert "private" in service_module.RETENTION_POLICIES
