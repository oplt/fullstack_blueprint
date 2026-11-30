"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.modules.speech.models import (
    SpeechJob,
)
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.repository import SpeechRepository
from backend.tests.fixtures.speech import (
    seed_user_and_recording as _seed_user_and_recording,
)
from sqlalchemy import select


@pytest.mark.asyncio
@pytest.mark.integration
async def test_finalized_recording_rejects_new_audio(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=b"\x1a\x45\xdf\xa3one",
        content_type="audio/webm",
        sequence=0,
    )
    await SpeechRepository(db).set_recording_status(recording.id, "finalized")
    await db.commit()
    with pytest.raises(SpeechError) as error:
        await service.upload_segment(
            recording_id=recording.id,
            user_id=user.id,
            data=b"\x1a\x45\xdf\xa3two",
            content_type="audio/webm",
            sequence=1,
        )
    assert error.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.integration
async def test_duplicate_finalize_creates_one_job(speech_db, monkeypatch):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=b"\x1a\x45\xdf\xa3one",
        content_type="audio/webm",
        sequence=0,
    )
    dispatch = AsyncMock()
    monkeypatch.setattr("backend.modules.speech.jobs.queue_recording_transcription", dispatch)
    first = await service.finalize(recording_id=recording.id, user_id=user.id)
    second = await service.finalize(recording_id=recording.id, user_id=user.id)
    assert first.job_id == second.job_id
    jobs = list(
        (await db.scalars(select(SpeechJob).where(SpeechJob.recording_id == recording.id))).all()
    )
    assert len(jobs) == 1


@pytest.mark.asyncio
@pytest.mark.integration
async def test_stale_worker_cannot_finish_or_renew_after_reclaim(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="fenced",
        job_type="transcribe",
    )
    await db.commit()
    first = await repo.claim_job(job.id)
    assert first is not None
    await db.commit()
    await db.execute(
        SpeechJob.__table__.update()
        .where(SpeechJob.id == job.id)
        .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=5))
    )
    await db.commit()
    second = await repo.claim_job(job.id)
    assert second is not None and second != first
    await db.commit()
    assert await repo.renew_job_lease(job.id, first) is False
    assert await repo.finish_job(job.id, claim_token=first, status="completed", result={}) is False
    assert await repo.owns_claim(job.id, second) is True


@pytest.mark.asyncio
@pytest.mark.integration
async def test_deleted_recording_rejects_stale_job_completion(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    owned = await repo.get_recording(recording.id, user.id)
    job, _ = await repo.get_or_create_job(
        owned, idempotency_key="delete-race", job_type="transcribe"
    )
    await db.commit()
    token = await repo.claim_job(job.id)
    assert token is not None
    await db.commit()

    await service.delete_recording(recording.id, user.id)

    assert not await repo.finish_job(
        job.id, claim_token=token, status="completed", result={"transcript_id": "stale"}
    )
    assert (await repo.get_job_by_id_unscoped(job.id)).status == "cancelled"
