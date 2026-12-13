"""Durable meeting action execution with exact-once replay."""

from __future__ import annotations

import asyncio
import shutil
import wave
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.core.db import session
from backend.modules.agents import execution_ledger
from backend.modules.ai import gateway as gateway_module
from backend.modules.ai.contracts import AiProviderResponse
from backend.modules.ai.models import AiToolApproval, AiToolExecution, AiWorkflowRun
from backend.modules.identity.models import User
from backend.modules.meetings.jobs import execute_meeting_analysis_job
from backend.modules.meetings.models import MeetingActionProposal
from backend.modules.meetings.schemas import MeetingActionUpdate, MeetingCreate, ParticipantCreate
from backend.modules.meetings.service import MeetingsService
from backend.modules.projects.models import ProjectTask
from backend.modules.projects.repository import ProjectsRepository
from backend.modules.speech import admission
from backend.modules.speech import service as speech_service
from backend.modules.speech.provider import ConfigurableSpeechProvider, SpeechError
from backend.modules.speech.repository import SpeechRepository
from backend.modules.speech.schemas import TranscriptionResponse, TranscriptionSegment
from backend.tests.fixtures.speech import FakeStorage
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


def _scripted_speech(monkeypatch):
    storage = FakeStorage()
    storage.check_connection_status = AsyncMock(return_value="ready")
    monkeypatch.setattr(speech_service, "object_storage", storage)
    for flag in (
        "STT_ENABLED",
        "MEETINGS_ENABLED",
        "MEETING_ANALYSIS_ENABLED",
        "MEETING_ANALYSIS_AUTO_START",
    ):
        monkeypatch.setattr(settings, flag, True)
    monkeypatch.setattr(settings, "RAG_ENABLED", False)
    monkeypatch.setattr(settings, "STORAGE_PUBLIC_READ", False)
    monkeypatch.setattr(settings, "PROCESSING_POLICY", "cloud_allowed")
    monkeypatch.setattr(admission, "acquire_concurrency_lease", AsyncMock(return_value="lease"))
    monkeypatch.setattr(admission, "release_concurrency_lease", AsyncMock())
    monkeypatch.setattr(admission, "reserve_speech_quota", AsyncMock())
    monkeypatch.setattr("backend.modules.speech.jobs.queue_recording_transcription", AsyncMock())
    monkeypatch.setattr(MeetingsService, "_enqueue_analysis_run", AsyncMock())
    monkeypatch.setattr(MeetingsService, "queue_meeting_memory", AsyncMock())
    raw_text = "Alex will fix the migration."
    speech = AsyncMock(
        return_value=TranscriptionResponse(
            text=raw_text,
            provider="scripted",
            model="scripted",
            segments=[
                TranscriptionSegment(text=raw_text, start_ms=0, end_ms=1000),
            ],
        )
    )
    monkeypatch.setattr(ConfigurableSpeechProvider, "transcribe", speech)
    return raw_text, speech


async def _capture_and_analyze(db, user, project_id, monkeypatch):
    raw_text, speech = _scripted_speech(monkeypatch)
    service = MeetingsService(db)
    meeting = await service.create(
        user_id=user.id,
        organization_id=None,
        payload=MeetingCreate(title="Planning", project_id=project_id),
    )
    started = await service.start(meeting.id, user.id, consent_acknowledged=True)
    await service.add_participant(
        meeting.id,
        user.id,
        ParticipantCreate(
            display_name="Alex", speaker_label="Speaker 1", user_id=user.id, identity_verified=True
        ),
    )
    audio = BytesIO()
    with wave.open(audio, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\0\0" * 16000)
    await speech_service.SpeechService(db).upload_segment(
        recording_id=started.recording_id,
        user_id=user.id,
        data=audio.getvalue(),
        content_type="audio/wav",
        sequence=0,
    )
    stopped = await service.stop(meeting.id, user.id)
    assert stopped.status == "processing"
    job = await SpeechRepository(db).get_job(
        started.recording_id, "transcribe", f"finalize:{started.recording_id}", user_id=user.id
    )
    transcript = await speech_service.SpeechService(db).execute_job(job.id, user.id)
    speech.assert_awaited_once()
    assert transcript.text == raw_text
    assert transcript.kind == "original"
    canonical = await service.transcript(meeting.id, user.id)
    assert canonical["raw_text"] == raw_text
    provider = SimpleNamespace(key="local", base_url=None)
    gateway = SimpleNamespace(
        select=lambda *_args, **_kwargs: (
            provider,
            SimpleNamespace(context_window=32000),
            "scripted",
        ),
        providers=SimpleNamespace(
            descriptors=lambda: [{"key": "local", "available": True}], get=lambda _key: provider
        ),
        models=None,
        generate=AsyncMock(
            return_value=AiProviderResponse(
                provider_key="local",
                model="scripted",
                output_json={
                    "summary": "Migration follow-up.",
                    "commitments": [
                        {
                            "title": "Fix migration",
                            "status": "suggested",
                            "assignee_mention": "Alex",
                            "priority": "high",
                            "evidence": [{"segment_id": canonical["segments"][0]["id"]}],
                        }
                    ],
                },
            )
        ),
    )
    monkeypatch.setattr(gateway_module, "AiModelGateway", lambda: gateway)
    run = await service.handle_transcript_finalized(
        recording_id=started.recording_id, user_id=user.id, transcript_id=transcript.id
    )
    assert run is not None
    gateway.generate.side_effect = ValueError("scripted model failure")
    await execute_meeting_analysis_job(run.id)
    await db.refresh(run)
    assert run.status == "failed"
    preserved = await service.transcript(meeting.id, user.id)
    assert preserved["raw_text"] == raw_text
    assert preserved["transcript_id"] == transcript.id
    gateway.generate.side_effect = None
    run = await service.create_analysis_run(meeting.id, user.id, force=True)
    await execute_meeting_analysis_job(run.id)
    await db.refresh(run)
    assert run.status == "completed"
    speech.assert_awaited_once()
    detail = await service.get(meeting.id, user.id)
    assert len(detail.actions) == 1
    assert detail.actions[0].status == "proposed"
    assert detail.actions[0].resolution_status == "needs_review"
    assert (
        await db.scalar(
            select(func.count())
            .select_from(ProjectTask)
            .where(ProjectTask.project_id == project_id)
        )
        == 0
    )
    assert (
        await db.scalar(
            select(func.count()).select_from(AiWorkflowRun).where(AiWorkflowRun.user_id == user.id)
        )
        == 0
    )
    return meeting.id, detail.actions[0].id


@pytest.mark.asyncio
@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg is required for the recording vertical slice",
)
async def test_approved_action_executes_once_and_replays_without_duplication(  # noqa: PLR0915
    migrated_db, monkeypatch
):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(execution_ledger, "SessionLocal", sessions)
    monkeypatch.setattr(session, "SessionLocal", sessions)
    try:
        user, project_id = await _seed(sessions)
        async with sessions() as db:
            meeting_id, action_id = await _capture_and_analyze(db, user, project_id, monkeypatch)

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
            assert (
                await db.scalar(
                    select(func.count())
                    .select_from(ProjectTask)
                    .where(ProjectTask.project_id == project_id)
                )
                == 0
            )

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
