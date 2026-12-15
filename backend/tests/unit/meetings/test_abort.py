"""Cancelling a recording keeps its meeting visible."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.meetings.models import Meeting
from backend.modules.meetings.service import MeetingsService


@pytest.mark.asyncio
async def test_abort_detaches_meeting_before_deleting_audio(monkeypatch):
    meeting = Meeting(
        id="meeting-1",
        user_id="user-1",
        recording_id="recording-1",
        title="Planning",
        status="recording",
        created_at=datetime.now(UTC),
    )
    flushed = False

    async def flush():
        nonlocal flushed
        assert meeting.recording_id is None
        assert meeting.status == "cancelled"
        flushed = True

    async def delete_recording(recording_id, user_id, organization_id):
        assert flushed
        assert (recording_id, user_id, organization_id) == ("recording-1", "user-1", None)

    monkeypatch.setattr(
        "backend.modules.meetings.service.SpeechService",
        lambda _db: SimpleNamespace(delete_recording=delete_recording),
    )
    service = MeetingsService.__new__(MeetingsService)
    service.db = SimpleNamespace(
        scalar=AsyncMock(return_value=meeting), flush=flush, commit=AsyncMock()
    )
    service._owned = AsyncMock(return_value=meeting)
    service.speech = SimpleNamespace(has_original_audio=AsyncMock(return_value=True))

    response = await service.abort(meeting.id, meeting.user_id, delete_audio=True)

    assert response.status == "cancelled"
    assert response.recording_id is None
    service.db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_delete_hard_deletes_meeting_without_recording():
    meeting = Meeting(
        id="meeting-1",
        user_id="user-1",
        title="Planning",
        status="scheduled",
        created_at=datetime.now(UTC),
    )
    execute = AsyncMock()
    service = MeetingsService.__new__(MeetingsService)
    service.db = SimpleNamespace(execute=execute, commit=AsyncMock())
    service._owned = AsyncMock(return_value=meeting)

    await service.delete(meeting.id, meeting.user_id)

    execute.assert_awaited_once()
    service.db.commit.assert_awaited_once()
    assert meeting.deleted_at is None
