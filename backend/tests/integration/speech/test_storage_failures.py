"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

import io
from unittest.mock import AsyncMock

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.core.storage import ObjectStorageError
from backend.modules.ai.models import AiToolExecution, AiWorkflowCheckpoint, AiWorkflowRun
from backend.modules.meetings.models import (
    Meeting,
    MeetingActionProposal,
)
from backend.modules.notes.models import VoiceNote
from backend.modules.speech.models import (
    SpeechDeletionTarget,
    SpeechRecording,
)
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.repository import SpeechRepository
from backend.tests.fixtures.speech import (
    one_shot_result as _one_shot_result,
)
from backend.tests.fixtures.speech import (
    seed_user_and_recording as _seed_user_and_recording,
)
from fastapi import UploadFile
from sqlalchemy import delete, func, select


@pytest.mark.asyncio
@pytest.mark.integration
async def test_one_shot_storage_failure_keeps_cleanup_target(speech_db):
    _sessions, db, user_ids = speech_db
    user, _recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    service.engine.transcribe_upload = AsyncMock(return_value=_one_shot_result())
    service.storage.upload_bytes = AsyncMock(side_effect=ObjectStorageError("unavailable"))
    before = await db.scalar(select(func.count()).select_from(SpeechRecording))
    before_targets = set((await db.scalars(select(SpeechDeletionTarget.id))).all())

    with pytest.raises(SpeechError) as error:
        await service.transcribe_upload(
            UploadFile(file=io.BytesIO(b"audio"), filename="recording.webm"),
            user_id=user.id,
            organization_id=None,
            mode="note",
            persist_audio=True,
            persist_transcript=True,
            idempotency_key="storage-down",
        )

    assert error.value.status_code == 503
    assert await db.scalar(select(func.count()).select_from(SpeechRecording)) == before
    targets = list(
        (
            await db.scalars(
                select(SpeechDeletionTarget).where(SpeechDeletionTarget.id.notin_(before_targets))
            )
        ).all()
    )
    assert len(targets) == 1 and targets[0].status == "pending"
    await db.execute(delete(SpeechDeletionTarget).where(SpeechDeletionTarget.id == targets[0].id))
    await db.commit()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_lost_assembly_claim_rolls_back_final_asset(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=b"\x1a\x45\xdf\xa3audio",
        content_type="audio/webm",
        sequence=0,
    )
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="assemble-lost",
        job_type="assemble",
    )
    await db.commit()
    job_id, recording_id, user_id = job.id, recording.id, user.id
    service.repo.finish_job = AsyncMock(return_value=False)

    with pytest.raises(SpeechError, match="lease was lost"):
        await service.execute_job(job_id, user_id)

    assets = await repo.list_assets(recording_id)
    assert all(asset.is_original for asset in assets)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_deletion_is_idempotent_and_uses_durable_targets(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    storage = service.storage
    await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=b"\x1a\x45\xdf\xa3delete-me",
        content_type="audio/webm",
        sequence=0,
    )
    key = next(iter(storage.objects))
    await service.delete_recording(recording.id, user.id)
    await service.delete_recording(recording.id, user.id)
    targets = list(
        (
            await db.scalars(
                select(SpeechDeletionTarget).where(
                    SpeechDeletionTarget.recording_id == recording.id
                )
            )
        ).all()
    )
    assert targets and all(target.status == "completed" for target in targets)
    assert key not in storage.objects


@pytest.mark.asyncio
@pytest.mark.integration
async def test_explicit_source_delete_removes_derived_notes_and_meetings(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    note = VoiceNote(user_id=user.id, recording_id=recording.id, title="Derived", body="secret")
    meeting = Meeting(user_id=user.id, recording_id=recording.id, title="Derived", summary="secret")
    db.add_all([note, meeting])
    await db.flush()
    action = MeetingActionProposal(
        meeting_id=meeting.id,
        title="Private follow-up",
        idempotency_key="private-action",
        evidence_json=[{"quote": "secret"}],
    )
    db.add(action)
    await db.flush()
    workflow = AiWorkflowRun(
        user_id=user.id,
        tenant_id=user.id,
        idempotency_key=f"meeting-action:{action.id}",
        state_json={"evidence": "secret"},
    )
    db.add(workflow)
    await db.flush()
    checkpoint = AiWorkflowCheckpoint(
        workflow_run_id=workflow.id,
        sequence=1,
        status="completed",
        state_json={"evidence": "secret"},
    )
    execution = AiToolExecution(
        workflow_run_id=workflow.id,
        tool_identifier="meeting.task.create",
        tool_version=1,
        input_hash="hash",
        idempotency_key=f"meeting-action:{action.id}",
        side_effect="write",
        input_json={"evidence": "secret"},
    )
    db.add_all([checkpoint, execution])
    await db.commit()
    note_id, meeting_id, workflow_id = note.id, meeting.id, workflow.id
    checkpoint_id, execution_id = checkpoint.id, execution.id

    await service.delete_recording(recording.id, user.id)

    db.expire_all()
    assert await db.get(VoiceNote, note_id) is None
    assert await db.get(Meeting, meeting_id) is None
    assert await db.get(AiWorkflowRun, workflow_id) is None
    assert await db.get(AiWorkflowCheckpoint, checkpoint_id) is None
    assert await db.get(AiToolExecution, execution_id) is None
