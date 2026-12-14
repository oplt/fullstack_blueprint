"""Meeting stop commits its durable state before speech dispatch."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.meetings.models import Meeting
from backend.modules.meetings.service import MeetingsService
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.service import FinalizationPreparation


def _meeting() -> Meeting:
    return Meeting(
        id="meeting-1",
        user_id="user-1",
        recording_id="recording-1",
        title="Planning",
        status="recording",
        created_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_stop_commits_processing_before_dispatch_and_returns_worker_state():
    meeting = _meeting()
    events: list[str] = []

    async def commit():
        assert meeting.status == "processing"
        events.append("commit")

    async def dispatch(_prepared, *, user_id):
        assert user_id == "user-1"
        assert events == ["commit"]
        events.append("dispatch")

    async def refresh(_meeting):
        assert events == ["commit", "dispatch"]
        meeting.status = "ready"  # A fast worker completed after the commit.

    service = MeetingsService.__new__(MeetingsService)
    service.db = SimpleNamespace(
        scalar=AsyncMock(return_value=meeting), commit=commit, refresh=refresh
    )
    service._owned = AsyncMock(return_value=meeting)
    service.speech = SimpleNamespace(
        prepare_finalization=AsyncMock(
            return_value=FinalizationPreparation("recording-1", "meeting", "job-1", True)
        ),
        dispatch_finalization=dispatch,
    )

    response = await service.stop(meeting.id, meeting.user_id)

    assert response.status == "ready"
    assert response.ended_at is not None
    assert events == ["commit", "dispatch"]
    service.speech.prepare_finalization.assert_awaited_once_with(
        "recording-1", "user-1", organization_id=None
    )


@pytest.mark.asyncio
async def test_empty_recording_fails_in_separate_transaction():
    meeting = _meeting()
    events: list[str] = []

    async def rollback():
        events.append("rollback")

    async def commit():
        assert events == ["rollback"]
        assert meeting.status == "failed"
        events.append("commit")

    service = MeetingsService.__new__(MeetingsService)
    service.db = SimpleNamespace(
        scalar=AsyncMock(return_value=meeting), rollback=rollback, commit=commit
    )
    service._owned = AsyncMock(return_value=meeting)
    service.speech = SimpleNamespace(
        prepare_finalization=AsyncMock(side_effect=SpeechError(422, "Recording has no audio")),
        dispatch_finalization=AsyncMock(),
    )

    with pytest.raises(SpeechError) as error:
        await service.stop(meeting.id, meeting.user_id)

    assert error.value.status_code == 422
    assert events == ["rollback", "commit"]
    assert meeting.ended_at is not None
    service.speech.dispatch_finalization.assert_not_awaited()


@pytest.mark.asyncio
async def test_duplicate_stop_preserves_terminal_state():
    meeting = _meeting()
    meeting.status = "completed"
    meeting.ended_at = datetime.now(UTC)
    service = MeetingsService.__new__(MeetingsService)
    service.db = SimpleNamespace(scalar=AsyncMock(return_value=meeting), commit=AsyncMock())
    service._owned = AsyncMock(return_value=meeting)
    service.speech = SimpleNamespace(prepare_finalization=AsyncMock())

    response = await service.stop(meeting.id, meeting.user_id)

    assert response.status == "completed"
    service.speech.prepare_finalization.assert_not_awaited()
    service.db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_unexpected_preparation_failure_rolls_back_without_ending_meeting():
    meeting = _meeting()
    service = MeetingsService.__new__(MeetingsService)
    service.db = SimpleNamespace(
        scalar=AsyncMock(return_value=meeting),
        rollback=AsyncMock(),
        commit=AsyncMock(),
    )
    service._owned = AsyncMock(return_value=meeting)
    service.speech = SimpleNamespace(
        prepare_finalization=AsyncMock(side_effect=RuntimeError("database failure"))
    )

    with pytest.raises(RuntimeError, match="database failure"):
        await service.stop(meeting.id, meeting.user_id)

    service.db.rollback.assert_awaited_once()
    service.db.commit.assert_not_awaited()
    assert meeting.status == "recording" and meeting.ended_at is None


@pytest.mark.asyncio
async def test_commit_failure_rolls_back_without_dispatch():
    meeting = _meeting()
    service = MeetingsService.__new__(MeetingsService)
    service.db = SimpleNamespace(
        scalar=AsyncMock(return_value=meeting),
        commit=AsyncMock(side_effect=RuntimeError("commit failed")),
        rollback=AsyncMock(),
    )
    service._owned = AsyncMock(return_value=meeting)
    service.speech = SimpleNamespace(
        prepare_finalization=AsyncMock(
            return_value=FinalizationPreparation("recording-1", "meeting", "job-1", True)
        ),
        dispatch_finalization=AsyncMock(),
    )

    with pytest.raises(RuntimeError, match="commit failed"):
        await service.stop(meeting.id, meeting.user_id)

    service.db.rollback.assert_awaited_once()
    service.speech.dispatch_finalization.assert_not_awaited()
