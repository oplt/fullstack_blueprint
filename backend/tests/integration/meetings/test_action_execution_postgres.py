"""Durable meeting action execution with exact-once replay."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.modules.agents import execution_ledger
from backend.modules.ai.models import AiToolApproval, AiToolExecution, AiWorkflowRun
from backend.modules.identity.models import User
from backend.modules.meetings.action_execution import (
    action_parameters,
    parameters_hash,
    tool_identifier_for,
)
from backend.modules.meetings.models import Meeting, MeetingActionProposal
from backend.modules.meetings.schemas import MeetingActionUpdate
from backend.modules.meetings.service import MeetingsService
from backend.modules.projects.models import ProjectTask
from backend.modules.projects.repository import ProjectsRepository
from backend.modules.speech.models import SpeechRecording, SpeechSegment, SpeechTranscript
from backend.modules.speech.provider import SpeechError
from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


async def _seed(sessions):
    user_id = uuid4().hex
    async with sessions() as db:
        user = User(
            id=user_id,
            email=f"{user_id}@example.test",
            password_hash=user_id,
            full_name="Alex",
        )
        db.add(user)
        await db.flush()
        project = await ProjectsRepository(db).create(user_id, "Blueprint", None)
        await db.commit()
        user = await db.get(User, user_id)
        return user, project.id


@pytest.mark.asyncio
async def test_approved_action_executes_once_and_replays_without_duplication(  # noqa: PLR0915
    migrated_db, monkeypatch
):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(execution_ledger, "SessionLocal", sessions)
    try:
        user, project_id = await _seed(sessions)
        async with sessions() as db:
            recording = SpeechRecording(
                user_id=user.id, project_id=project_id, mode="meeting", status="completed"
            )
            db.add(recording)
            await db.flush()
            transcript = SpeechTranscript(
                recording_id=recording.id, version=1, text="I will fix the migration."
            )
            db.add(transcript)
            await db.flush()
            segment = SpeechSegment(
                transcript_id=transcript.id,
                start_ms=0,
                end_ms=1000,
                text="I will fix the migration.",
            )
            db.add(segment)
            await db.flush()
            meeting = Meeting(
                user_id=user.id,
                project_id=project_id,
                recording_id=recording.id,
                title="Planning",
                status="completed",
            )
            db.add(meeting)
            await db.flush()
            action = MeetingActionProposal(
                meeting_id=meeting.id,
                action_type="task.create",
                title="Fix migration",
                description="Repair Alembic head",
                priority="high",
                assignee_id=user.id,
                status="proposed",
                requires_approval=True,
                action_key="logical-action",
                revision=1,
                transcript_version=1,
                resolution_status="needs_review",
                evidence_json=[
                    {
                        "segment_id": segment.id,
                        "start_ms": 0,
                        "end_ms": 1000,
                        "text": "I will fix the migration.",
                        "speaker": None,
                    }
                ],
                idempotency_key="logical-action",
                position=0,
            )
            db.add(action)
            await db.flush()
            parameters = action_parameters(action, meeting)
            action.parameters_json = parameters
            action.parameters_hash = parameters_hash(
                meeting_id=meeting.id,
                action_key=action.action_key,
                revision=action.revision,
                tool_identifier=tool_identifier_for(action.action_type),
                parameters=parameters,
            )
            await db.commit()
            meeting_id = meeting.id
            action_id = action.id

        async with sessions() as db:
            service = MeetingsService(db)
            with pytest.raises(SpeechError) as unresolved:
                await service.approve(
                    meeting_id, user.id, [action_id], expected_revisions={action_id: 1}
                )
            assert unresolved.value.status_code == 409
            reviewed = await service.update_action(
                meeting_id,
                action_id,
                user.id,
                MeetingActionUpdate(reviewed=True, expected_revision=1),
            )
            assert reviewed.revision == 2
            assert reviewed.resolution_status == "resolved"
            approved = await service.approve(
                meeting_id, user.id, [action_id], expected_revisions={action_id: 2}
            )
            assert approved[0].status == "approved"
            edited = await service.update_action(
                meeting_id,
                action_id,
                user.id,
                MeetingActionUpdate(
                    title="Fix the Alembic migration",
                    reviewed=True,
                    expected_revision=2,
                ),
            )
            assert edited.status == "proposed"
            assert edited.approved_at is None
            assert edited.revision == 3
            approved = await service.approve(
                meeting_id, user.id, [action_id], expected_revisions={action_id: 3}
            )
            assert approved[0].status == "approved"

        async def execute_once():
            async with sessions() as db:
                return await MeetingsService(db).execute(
                    meeting_id,
                    user,
                    [action_id],
                    idempotency_key="batch-1",
                    expected_revisions={action_id: 3},
                )

        outcomes = await asyncio.gather(execute_once(), execute_once(), return_exceptions=True)
        results = [item for item in outcomes if not isinstance(item, Exception)]
        assert results
        assert all([action.id for action in item.executed] == [action_id] for item in results)
        assert all(
            isinstance(item, SpeechError) and item.status_code == 409
            for item in outcomes
            if isinstance(item, Exception)
        )

        async with sessions() as db:
            action = await db.get(MeetingActionProposal, action_id)
            assert action is not None
            assert action.status == "executed"
            assert action.execution_ref
            task_count = await db.scalar(
                select(func.count())
                .select_from(ProjectTask)
                .where(ProjectTask.project_id == project_id)
            )
            execution = await db.scalar(
                select(AiToolExecution).where(
                    AiToolExecution.workflow_run_id.is_not(None),
                    AiToolExecution.tool_identifier == "projects.create_task",
                )
            )
            workflow = await db.scalar(
                select(AiWorkflowRun).where(AiWorkflowRun.id == execution.workflow_run_id)
            )
            approval = await db.scalar(
                select(AiToolApproval).where(AiToolApproval.id == execution.approval_id)
            )
        assert task_count == 1
        assert execution is not None
        assert execution.status == "completed"
        assert workflow is not None
        assert workflow.status == "completed"
        assert approval is not None
        assert approval.approved_by_user_id == user.id
        assert approval.tenant_id == user.id

        async with sessions() as db:
            service = MeetingsService(db)
            repeated = await service.execute(
                meeting_id,
                user,
                [action_id],
                idempotency_key="batch-1",
                expected_revisions={action_id: 3},
            )
            assert [item.id for item in repeated.executed] == [action_id]
            with pytest.raises(SpeechError) as conflict:
                await service.execute(meeting_id, user, [], idempotency_key="batch-1")
            assert conflict.value.status_code == 409

        async with sessions() as db:
            with pytest.raises(SpeechError) as stale:
                await MeetingsService(db).execute(
                    meeting_id,
                    user,
                    [action_id],
                    idempotency_key="batch-stale",
                    expected_revisions={action_id: 4},
                )
            assert stale.value.status_code == 409

        async with sessions() as db:
            service = MeetingsService(db)
            replay = await service.execute(meeting_id, user, [action_id])
            assert replay.executed == []
            assert replay.skipped == [action_id]

        async with sessions() as db:
            task_count = await db.scalar(
                select(func.count())
                .select_from(ProjectTask)
                .where(ProjectTask.project_id == project_id)
            )
        assert task_count == 1
    finally:
        await engine.dispose()
