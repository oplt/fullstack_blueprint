"""Phase 5/6: evidence-backed decisions and action proposal extraction."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.modules.meetings.action_execution import action_parameters
from backend.modules.meetings.analysis_contracts import (
    CommitmentCandidate,
    DecisionCandidate,
    EvidenceRef,
    MeetingAnalysis,
)
from backend.modules.meetings.models import Meeting
from backend.modules.meetings.schemas import MeetingActionUpdate, MeetingCreate
from backend.modules.meetings.service import MeetingsService
from backend.modules.speech.provider import SpeechError
from pydantic import ValidationError


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["owner", "editor", "viewer"])
async def test_proposal_project_requires_edit_permission(monkeypatch, role):
    projects = SimpleNamespace(
        get_project=AsyncMock(return_value=SimpleNamespace(organization_id=None)),
        repo=SimpleNamespace(get_membership=AsyncMock(return_value=SimpleNamespace(role=role))),
    )
    monkeypatch.setattr("backend.modules.meetings.service.ProjectsService", lambda _db: projects)
    service = MeetingsService(AsyncMock())
    action = SimpleNamespace(action_type="task.create", parameters_json={})
    if role == "viewer":
        with pytest.raises(SpeechError):
            await service._review_action_project(_meeting(), action, {"project_id": "new"}, "user")
    else:
        assert (
            await service._review_action_project(_meeting(), action, {"project_id": "new"}, "user")
            == "new"
        )


def test_task_parameters_use_reviewed_project_instead_of_meeting_default():
    action = SimpleNamespace(
        action_type="task.create",
        title="Prepare proposal",
        description=None,
        parameters_json={"project_id": "reviewed-project"},
        priority="medium",
        due_date=None,
        assignee_id=None,
    )
    assert (
        action_parameters(action, SimpleNamespace(project_id="original-project"))["project_id"]
        == "reviewed-project"
    )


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


def test_meeting_timezone_must_be_valid_iana_name():
    meeting = MeetingCreate(title="Planning", timezone="Europe/Amsterdam")
    assert meeting.timezone == "Europe/Amsterdam"
    with pytest.raises(ValidationError):
        MeetingCreate(title="Planning", timezone="Not/A_Timezone")


@pytest.mark.asyncio
async def test_analysis_creates_evidence_backed_decisions(monkeypatch) -> None:
    monkeypatch.setattr(settings, "RAG_ENABLED", False)
    service = MeetingsService(AsyncMock())
    service.speech.get_recording = AsyncMock(return_value=None)
    meeting = _meeting()
    meeting.created_at = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    service.repo = AsyncMock()
    service.repo.get.return_value = meeting
    service.repo.next_analysis_version.return_value = 2
    service.repo.list_participants.return_value = [
        SimpleNamespace(user_id="user-2", display_name="Alex", speaker_label="Speaker 2")
    ]
    service.repo.get_decision_by_key.return_value = None
    service.repo.get_action_by_key.return_value = None
    service.transcript = AsyncMock(
        return_value={
            "meeting_id": meeting.id,
            "recording_id": "rec-1",
            "transcript_id": "tr-1",
            "transcript_version": 1,
            "text": "",
            "language": "en",
            "segments": [
                {
                    "id": "seg-1",
                    "start_ms": 0,
                    "end_ms": 1000,
                    "text": "We decided to ship.",
                    "speaker": "Speaker 1",
                },
                {
                    "id": "seg-2",
                    "start_ms": 1000,
                    "end_ms": 2000,
                    "text": "Alex will test it by Friday.",
                    "speaker": "Speaker 2",
                },
            ],
        }
    )
    analysis = MeetingAnalysis(
        summary="The team agreed to ship and Alex will test it.",
        decisions=[
            DecisionCandidate(
                title="Ship the release",
                status="confirmed",
                evidence=[EvidenceRef(segment_id="seg-1")],
            )
        ],
        commitments=[
            CommitmentCandidate(
                title="Test the release",
                status="accepted",
                assignee_mention="Alex",
                due_date_mention="Friday",
                evidence=[EvidenceRef(segment_id="seg-2")],
            )
        ],
    )

    class AnalysisService:
        def __init__(self, **_kwargs) -> None:
            pass

        async def analyze(self, _segments, *, meeting_date):
            assert meeting_date.isoformat() == "2026-12-01"
            return analysis

    monkeypatch.setattr("backend.modules.meetings.service.MeetingAnalysisService", AnalysisService)
    service.repo.add_decision.side_effect = lambda _meeting, **kw: SimpleNamespace(
        id="dec-1",
        title=kw["title"],
        rationale=kw["rationale"],
        status=kw["status"],
        analysis_version=kw["analysis_version"],
        evidence_json=kw["evidence_json"],
        created_at=datetime.now(UTC),
    )
    service.repo.add_action.side_effect = lambda _meeting, **kw: SimpleNamespace(
        id="act-1",
        action_type=kw["action_type"],
        title=kw["title"],
        description=kw.get("description"),
        assignee_id=kw.get("assignee_id"),
        priority=kw["priority"],
        due_date=kw.get("due_date"),
        status=kw["status"],
        requires_approval=kw["requires_approval"],
        analysis_version=kw["analysis_version"],
        evidence_json=kw["evidence_json"],
        execution_ref=None,
    )

    result = await service.analyze("meeting-1", "user-1")

    assert result.summary
    assert len(result.decisions) == 1
    assert result.decisions[0].evidence_json[0]["segment_id"] == "seg-1"
    assert result.decisions[0].evidence_json[0]["text"] == "We decided to ship."
    assert len(result.actions) == 1
    assert result.actions[0].evidence_json[0]["segment_id"] == "seg-2"
    assert result.actions[0].assignee_id == "user-2"
    assert str(result.actions[0].due_date) == "2026-12-04"
    service.db.commit.assert_awaited()


@pytest.mark.asyncio
async def test_analysis_unavailable_marks_degraded_without_keyword_tasks(monkeypatch) -> None:
    monkeypatch.setattr(settings, "RAG_ENABLED", False)

    class UnavailableAnalysis:
        def __init__(self, **_kwargs):
            pass

        async def analyze(self, *_args, **_kwargs):
            raise RuntimeError("provider unavailable")

    monkeypatch.setattr(
        "backend.modules.meetings.service.MeetingAnalysisService", UnavailableAnalysis
    )
    service = MeetingsService(AsyncMock())
    service.speech.get_recording = AsyncMock(return_value=None)
    meeting = _meeting()
    service.repo = AsyncMock()
    service.repo.get.return_value = meeting
    service.repo.list_decisions.return_value = []
    service.repo.list_actions.return_value = []
    service.transcript = AsyncMock(
        return_value={
            "segments": [{"id": "seg-1", "start_ms": 0, "end_ms": 1, "text": "We decided to ship."}]
        }
    )

    result = await service.analyze("meeting-1", "user-1")

    assert result.decisions == []
    assert result.actions == []
    assert meeting.metadata_json["analysis_status"] == "degraded"
    assert meeting.metadata_json["analysis_source"] == "unavailable"
    service.repo.add_action.assert_not_awaited()
    service.repo.add_decision.assert_not_awaited()


@pytest.mark.asyncio
async def test_editing_approved_action_invalidates_approval() -> None:
    service = MeetingsService(AsyncMock())
    meeting = _meeting()
    meeting.project_id = "project-1"
    action = SimpleNamespace(
        id="act-1",
        action_type="task.create",
        title="Original",
        description=None,
        priority="medium",
        due_date=None,
        assignee_id=None,
        status="approved",
        resolution_status="resolved",
        requires_approval=True,
        revision=1,
        action_key="key-1",
        approved_by="user-1",
        approved_at=datetime.now(UTC),
        parameters_json={},
        parameters_hash="old-hash",
        evidence_json=[{"segment_id": "seg-1"}],
    )
    service._owned = AsyncMock(return_value=meeting)
    service.repo = AsyncMock()
    service.repo.get_actions.return_value = [action]

    updated = await service.update_action(
        meeting.id,
        action.id,
        "user-1",
        MeetingActionUpdate(title="Edited", priority="high", expected_revision=1),
    )

    assert updated.status == "proposed"
    assert updated.revision == 2
    assert action.approved_by is None
    assert action.parameters_hash != "old-hash"
    service.db.commit.assert_awaited()


@pytest.mark.asyncio
async def test_stale_approved_parameters_are_not_executed() -> None:
    service = MeetingsService(AsyncMock())
    meeting = _meeting()
    meeting.project_id = "project-1"
    action = SimpleNamespace(
        id="act-1",
        action_type="task.create",
        title="Fix migration",
        description=None,
        priority="medium",
        due_date=None,
        assignee_id=None,
        status="approved",
        resolution_status="resolved",
        approved_at=datetime.now(UTC),
        requires_approval=True,
        revision=1,
        action_key="key-1",
        approved_by="user-1",
        parameters_json={},
        parameters_hash="stale",
        evidence_json=[{"segment_id": "seg-1"}],
    )
    service._owned = AsyncMock(return_value=meeting)
    service.repo = AsyncMock()
    service.repo.get_actions.return_value = [action]

    result = await service.execute(
        meeting.id,
        SimpleNamespace(id="user-1"),
        [action.id],
        expected_revisions={action.id: 1},
    )

    assert result.executed == []
    assert result.failed == [action.id]
    assert result.outcomes[0].status == "requires_review"
    assert result.outcomes[0].error_code == "revision_or_evidence_changed"


@pytest.mark.asyncio
async def test_recent_executing_action_without_workflow_is_not_failed() -> None:
    service = MeetingsService(AsyncMock())
    meeting = _meeting()
    meeting.project_id = "project-1"
    action = SimpleNamespace(
        id="act-executing",
        action_type="task.create",
        title="Fix migration",
        description=None,
        priority="medium",
        due_date=None,
        assignee_id=None,
        status="executing",
        resolution_status="resolved",
        approved_at=datetime.now(UTC),
        requires_approval=True,
        revision=1,
        action_key="key-executing",
        approved_by="user-1",
        parameters_json={"project_id": "project-1"},
        parameters_hash="hash",
        evidence_json=[{"segment_id": "seg-1"}],
        updated_at=datetime.now(UTC),
    )
    service._owned = AsyncMock(return_value=meeting)
    service.repo = AsyncMock()
    service.repo.get_actions.return_value = [action]
    service.db.scalar = AsyncMock(return_value=None)

    result = await service.execute(
        meeting.id,
        SimpleNamespace(id="user-1"),
        [action.id],
        expected_revisions={action.id: 1},
    )

    assert result.failed == []
    assert result.skipped == [action.id]
    assert action.status == "executing"
    assert result.outcomes[0].status == "running"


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
async def test_execute_waits_for_finalized_meeting() -> None:
    service = MeetingsService(AsyncMock())
    meeting = _meeting()
    meeting.status = "processing"
    service._owned = AsyncMock(return_value=meeting)

    with pytest.raises(SpeechError) as error:
        await service.execute(meeting.id, SimpleNamespace(id="user-1"), ["act-1"])

    assert error.value.status_code == 409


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
async def test_ask_unicode_fallback_matches_multilingual_segment() -> None:
    service = MeetingsService(AsyncMock())
    service.repo = AsyncMock()
    service.repo.get.return_value = _meeting()
    service.transcript = AsyncMock(
        return_value={
            "segments": [
                {"id": "seg-tr", "start_ms": 0, "text": "Müşteri kayıtlarını kontrol edeceğiz."},
            ]
        }
    )

    result = await service.ask("meeting-1", "user-1", "hangi kayıtları kontrol edeceğiz")

    assert result.mode == "excerpts"
    assert result.citations[0]["segment_id"] == "seg-tr"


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
    service._document_is_live = AsyncMock(return_value=True)

    await service.ask(meeting.id, meeting.user_id, "question")
    assert captured[0].filters == {
        "document_ids": ["this-meeting-document"],
        "organization_scoped": True,
        "organization_id": None,
    }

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


@pytest.mark.asyncio
async def test_start_requires_acknowledged_recording_consent() -> None:
    service = MeetingsService(AsyncMock())
    meeting = _meeting()
    service._owned = AsyncMock(return_value=meeting)
    service.repo = AsyncMock()

    with pytest.raises(SpeechError) as error:
        await service.start(meeting.id, "user-1")

    assert error.value.status_code == 422
    service.repo.create.assert_not_called()


@pytest.mark.asyncio
async def test_approval_rejects_proposal_revision_changed_since_review():
    service = MeetingsService(AsyncMock())
    service._owned = AsyncMock(return_value=_meeting())
    service.repo = AsyncMock()
    service.repo.get_actions.return_value = [SimpleNamespace(id="action", revision=2)]
    with pytest.raises(SpeechError, match="changed"):
        await service.approve("meeting-1", "user-1", ["action"], expected_revisions={"action": 1})
    service.db.commit.assert_not_awaited()


def test_action_update_requires_expected_revision_and_rejects_null_title():
    with pytest.raises(ValidationError):
        MeetingActionUpdate(title="Edited")
    with pytest.raises(ValidationError):
        MeetingActionUpdate(expected_revision=1, title=None)


@pytest.mark.asyncio
async def test_update_action_requires_current_revision_and_reviewable_state() -> None:
    service = MeetingsService(AsyncMock())
    meeting = _meeting()
    meeting.project_id = "project-1"
    action = SimpleNamespace(
        id="act-1",
        action_type="task.create",
        title="Original",
        description=None,
        priority="medium",
        due_date=None,
        assignee_id=None,
        status="approved",
        resolution_status="resolved",
        revision=2,
        action_key="key-1",
        approved_by="user-1",
        approved_at=datetime.now(UTC),
        parameters_json={"project_id": "project-1"},
        parameters_hash="old-hash",
        evidence_json=[{"segment_id": "seg-1"}],
    )
    service._owned = AsyncMock(return_value=meeting)
    service.repo = AsyncMock()
    service.repo.get_actions.return_value = [action]

    with pytest.raises(SpeechError) as stale:
        await service.update_action(
            meeting.id,
            action.id,
            "user-1",
            MeetingActionUpdate(title="Edited", expected_revision=1),
        )
    assert stale.value.status_code == 409

    action.status = "declined"
    with pytest.raises(SpeechError) as terminal:
        await service.update_action(
            meeting.id,
            action.id,
            "user-1",
            MeetingActionUpdate(title="Edited", expected_revision=2),
        )
    assert terminal.value.status_code == 409
