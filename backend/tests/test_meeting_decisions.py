"""Phase 5/6: evidence-backed decisions and action proposal extraction."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.core.config import settings
from backend.modules.meetings.models import Meeting
from backend.modules.meetings.service import MeetingsService


def _meeting() -> Meeting:
    now = datetime.now(UTC)
    return Meeting(
        id="meeting-1",
        user_id="user-1",
        organization_id=None,
        project_id=None,
        recording_id="rec-1",
        title="Sprint planning",
        status="completed",
        language="en",
        summary=None,
        metadata_json={},
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_analysis_creates_evidence_backed_decisions(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AI_ENABLED", False)
    monkeypatch.setattr(settings, "RAG_ENABLED", False)
    service = MeetingsService(AsyncMock())
    meeting = _meeting()
    service.repo = AsyncMock()
    service.repo.get.return_value = meeting
    service.repo.clear_proposals.return_value = None
    service.transcript = AsyncMock(
        return_value={
            "meeting_id": meeting.id,
            "recording_id": "rec-1",
            "transcript_id": "tr-1",
            "text": "",
            "language": "en",
            "segments": [
                {"id": "seg-1", "start_ms": 0, "end_ms": 1000, "text": "We decided to ship."},
                {"id": "seg-2", "start_ms": 1000, "end_ms": 2000, "text": "We need to test it."},
            ],
        }
    )
    service.repo.add_decision.side_effect = lambda _meeting, **kw: SimpleNamespace(
        id="dec-1",
        title=kw["title"],
        rationale=kw["rationale"],
        status=kw["status"],
        evidence_json=kw["evidence_json"],
        created_at=datetime.now(UTC),
    )
    service.repo.add_action.side_effect = lambda _meeting, **kw: SimpleNamespace(
        id="act-1",
        action_type=kw["action_type"],
        title=kw["title"],
        description=kw.get("description"),
        assignee_id=None,
        priority=kw["priority"],
        due_date=None,
        status=kw["status"],
        requires_approval=kw["requires_approval"],
        evidence_json=kw["evidence_json"],
        execution_ref=None,
    )

    result = await service.analyze("meeting-1", "user-1")

    assert result.summary
    assert len(result.decisions) == 1
    assert result.decisions[0].evidence_json[0]["segment_id"] == "seg-1"
    assert len(result.actions) == 1
    assert result.actions[0].evidence_json[0]["segment_id"] == "seg-2"
    service.db.commit.assert_awaited()


@pytest.mark.asyncio
async def test_execute_requires_approval() -> None:
    service = MeetingsService(AsyncMock())
    service.repo = AsyncMock()
    service.repo.get.return_value = _meeting()
    service.repo.get_actions.return_value = [
        SimpleNamespace(
            id="act-1",
            status="proposed",
            requires_approval=True,
            action_type="task.create",
            evidence_json=[{"segment_id": "seg-1"}],
        )
    ]

    result = await service.execute("meeting-1", SimpleNamespace(id="user-1"), ["act-1"])
    assert result.failed == ["act-1"]
    assert result.executed == []


@pytest.mark.asyncio
async def test_ask_returns_citations() -> None:
    service = MeetingsService(AsyncMock())
    service.repo = AsyncMock()
    service.repo.get.return_value = _meeting()
    service.transcript = AsyncMock(
        return_value={
            "segments": [
                {"id": "seg-1", "start_ms": 0, "text": "We should improve speech recognition."},
                {"id": "seg-2", "start_ms": 100, "text": "Unrelated chatter."},
            ]
        }
    )

    result = await service.ask("meeting-1", "user-1", "speech recognition")

    assert "speech recognition" in result.answer.lower()
    assert result.citations[0]["segment_id"] == "seg-1"


@pytest.mark.asyncio
async def test_meeting_question_searches_only_its_indexed_transcript(monkeypatch) -> None:
    monkeypatch.setattr(settings, "RAG_ENABLED", True)
    service = MeetingsService(AsyncMock())
    meeting = _meeting()
    meeting.recording_id = None
    meeting.metadata_json = {"rag_document_id": "this-meeting-document"}
    service.repo = AsyncMock()
    service.repo.get.return_value = meeting
    captured = []

    async def retrieve(request):
        captured.append(request)
        return SimpleNamespace(chunks=[])

    monkeypatch.setattr(
        "backend.modules.meetings.service.RagPipelineService",
        lambda _db: SimpleNamespace(retrieval=SimpleNamespace(retrieve=retrieve)),
    )
    service.transcript = AsyncMock(return_value={"segments": []})

    await service.ask(meeting.id, meeting.user_id, "question")
    assert captured[0].filters == {"document_ids": ["this-meeting-document"]}

    meeting.metadata_json = {}
    await service.ask(meeting.id, meeting.user_id, "question")
    assert len(captured) == 1


@pytest.mark.asyncio
async def test_analysis_passes_authorized_organization_to_transcript() -> None:
    service = MeetingsService(AsyncMock())
    meeting = _meeting()
    meeting.organization_id = "organization-1"
    service._owned = AsyncMock(return_value=meeting)
    service.transcript = AsyncMock(side_effect=RuntimeError("stop after scope check"))

    with pytest.raises(RuntimeError, match="scope check"):
        await service.analyze(meeting.id, meeting.user_id, meeting.organization_id)

    service.transcript.assert_awaited_once_with(
        meeting.id, meeting.user_id, meeting.organization_id
    )
