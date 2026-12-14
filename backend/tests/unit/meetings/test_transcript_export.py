"""Original machine text remains available after canonical corrections."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.meetings import service as meetings_service


@pytest.mark.asyncio
async def test_transcript_exposes_original_text_after_correction(monkeypatch) -> None:
    original = SimpleNamespace(
        id="original",
        kind="original",
        version=1,
        text="Grüße\n世界",
        segments=[],
        created_by_user_id=None,
    )
    revised = SimpleNamespace(
        id="revised",
        kind="revised",
        version=2,
        text="Corrected text",
        language="de",
        created_by_user_id="user",
        segments=[
            SimpleNamespace(
                id="segment", start_ms=0, end_ms=1000, text="Corrected text", speaker_id=None
            )
        ],
    )
    detail = SimpleNamespace(organization_id="org", transcripts=[original, revised])
    get_recording = AsyncMock(return_value=detail)
    monkeypatch.setattr(
        meetings_service, "SpeechService", lambda _db: SimpleNamespace(get_recording=get_recording)
    )
    service = meetings_service.MeetingsService(SimpleNamespace())
    service._owned = AsyncMock(
        return_value=SimpleNamespace(id="meeting", recording_id="recording", organization_id="org")
    )

    result = await service.transcript("meeting", "user", "org")

    assert result["raw_text"] == "Grüße\n世界"
    assert result["raw_version"] == 1
    assert result["canonical_text"] == "Corrected text"
    assert result["transcript_version"] == 2
    assert result["corrected"] is True
    get_recording.assert_awaited_once_with("recording", "user", "org", transcript_limit=None)


@pytest.mark.asyncio
async def test_plain_text_remains_downloadable_without_timestamped_segments(monkeypatch) -> None:
    original = SimpleNamespace(
        id="original",
        kind="original",
        version=1,
        text="Plain transcript",
        language="en",
        segments=[],
        created_by_user_id=None,
    )
    detail = SimpleNamespace(organization_id="org", transcripts=[original])
    monkeypatch.setattr(
        meetings_service,
        "SpeechService",
        lambda _db: SimpleNamespace(get_recording=AsyncMock(return_value=detail)),
    )
    service = meetings_service.MeetingsService(SimpleNamespace())
    service._owned = AsyncMock(
        return_value=SimpleNamespace(id="meeting", recording_id="recording", organization_id="org")
    )

    result = await service.transcript("meeting", "user", "org")

    assert result["raw_text"] == "Plain transcript"
    assert result["segments"] == []


@pytest.mark.asyncio
async def test_latest_text_only_machine_revision_remains_canonical(monkeypatch) -> None:
    original = SimpleNamespace(
        id="original",
        kind="original",
        version=1,
        text="Original words",
        language="en",
        created_by_user_id=None,
        segments=[
            SimpleNamespace(
                id="segment", start_ms=0, end_ms=1000, text="Original words", speaker_id=None
            )
        ],
    )
    revised = SimpleNamespace(
        id="revised",
        kind="revised",
        version=2,
        text="Newer words",
        language="en",
        segments=[],
        created_by_user_id=None,
    )
    detail = SimpleNamespace(organization_id="org", transcripts=[original, revised])
    monkeypatch.setattr(
        meetings_service,
        "SpeechService",
        lambda _db: SimpleNamespace(get_recording=AsyncMock(return_value=detail)),
    )
    service = meetings_service.MeetingsService(SimpleNamespace())
    service._owned = AsyncMock(
        return_value=SimpleNamespace(id="meeting", recording_id="recording", organization_id="org")
    )

    result = await service.transcript("meeting", "user", "org")

    assert result["canonical_text"] == "Newer words"
    assert result["transcript_version"] == 2
    assert result["segments"] == []
    assert result["raw_text"] == "Original words"
    assert result["corrected"] is False


@pytest.mark.asyncio
async def test_meeting_detail_exposes_persisted_insights() -> None:
    meeting = SimpleNamespace(
        id="meeting",
        title="Planning",
        status="ready",
        recording_id=None,
        created_at=datetime.now(UTC),
        metadata_json={
            "analysis": {
                "topics": ["Launch"],
                "risks": ["Blocked by review"],
                "open_questions": ["Who approves?"],
            }
        },
    )
    service = meetings_service.MeetingsService(SimpleNamespace())
    service._owned = AsyncMock(return_value=meeting)
    service._refresh_processing_state = AsyncMock(return_value=None)
    service.repo.get_latest_analysis_run = AsyncMock(return_value=None)
    service.repo.list_participants = AsyncMock(return_value=[])
    service.repo.list_decisions = AsyncMock(return_value=[])
    service.repo.list_actions = AsyncMock(return_value=[])

    result = await service.get("meeting", "user")

    assert result.topics == ["Launch"]
    assert result.risks == ["Blocked by review"]
    assert result.open_questions == ["Who approves?"]
