from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.agents.workflow import AgentWorkflowService
from backend.modules.ai.approval_service import _approval_error_detail
from backend.modules.meetings.service import MeetingsService
from backend.modules.notes.service import NotesService
from backend.modules.projects.errors import ProjectError, ProjectErrorCode
from backend.modules.speech.provider import SpeechError


def test_approval_failure_keeps_project_error_detail() -> None:
    error = ProjectError(ProjectErrorCode.PROJECT_NOT_FOUND)

    assert _approval_error_detail(error) == "Project not found"


@pytest.mark.asyncio
async def test_note_link_maps_missing_project_without_leaking_project_error() -> None:
    service = object.__new__(NotesService)
    service.projects = SimpleNamespace(
        get_project=AsyncMock(side_effect=ProjectError(ProjectErrorCode.PROJECT_NOT_FOUND))
    )

    with pytest.raises(SpeechError) as exc:
        await service._validate_links(
            user_id="owner",
            organization_id=None,
            recording_id=None,
            transcript_id=None,
            conversation_id=None,
            project_id="project-1",
        )

    assert exc.value.status_code == 404
    assert str(exc.value) == "Project not found"


@pytest.mark.asyncio
async def test_meeting_participants_fail_closed_when_project_access_is_revoked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = object.__new__(MeetingsService)
    service.db = None
    monkeypatch.setattr(
        "backend.modules.meetings.service.ProjectsService.filter_member_ids",
        AsyncMock(side_effect=ProjectError(ProjectErrorCode.PROJECT_NOT_FOUND)),
    )
    meeting = SimpleNamespace(user_id="owner", project_id="project-1", organization_id=None)
    participants = [SimpleNamespace(user_id="other")]

    allowed = await service._allowed_participant_ids(meeting, participants)

    assert allowed == {"owner"}


@pytest.mark.asyncio
async def test_agent_workflow_marks_setup_failed_on_project_scope_error() -> None:
    service = object.__new__(AgentWorkflowService)
    service._resolve_scope = AsyncMock(side_effect=ProjectError(ProjectErrorCode.PROJECT_NOT_FOUND))
    service._fail_setup = AsyncMock()
    workflow = SimpleNamespace(state_json={})

    with pytest.raises(ProjectError):
        await service._execute(SimpleNamespace(), workflow, SimpleNamespace())

    service._fail_setup.assert_awaited_once_with(workflow)
