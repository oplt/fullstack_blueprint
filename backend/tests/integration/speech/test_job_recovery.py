"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.modules.speech.models import (
    SpeechJob,
    SpeechRecording,
    SpeechTranscript,
)
from backend.modules.speech.provider import SpeechError, SpeechErrorKind
from backend.modules.speech.repository import MAX_SPEECH_JOB_ATTEMPTS, SpeechRepository
from backend.tests.fixtures.speech import (
    seed_user_and_recording as _seed_user_and_recording,
)
from sqlalchemy import func, select


@pytest.mark.asyncio
@pytest.mark.integration
async def test_recovery_modes_are_fetched_in_one_batch_and_exclude_deleted(speech_db):
    _sessions, db, user_ids = speech_db
    meeting_user, meeting, _ = await _seed_user_and_recording(db, mode="meeting")
    deleted_user, deleted, _ = await _seed_user_and_recording(db)
    user_ids.extend([meeting_user.id, deleted_user.id])
    deleted.status = "deleted"
    await db.commit()

    modes = await SpeechRepository(db).recording_modes_for_recovery({meeting.id, deleted.id})

    assert modes == {meeting.id: "meeting"}


@pytest.mark.asyncio
@pytest.mark.integration
async def test_abandoned_job_lease_is_reclaimable(speech_db):
    sessions, db, user_ids = speech_db
    user, recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="abandoned",
        job_type="transcribe",
    )
    await db.commit()
    token = await repo.claim_job(job.id)
    assert token is not None
    await db.commit()
    async with sessions() as other:
        other_repo = SpeechRepository(other)
        assert await other_repo.claim_job(job.id) is None
        await other.execute(
            SpeechJob.__table__.update()
            .where(SpeechJob.id == job.id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=10))
        )
        await other.commit()
        assert await other_repo.claim_job(job.id) is not None
        await other.commit()
    refreshed = await db.get(SpeechJob, job.id)
    await db.refresh(refreshed)
    assert refreshed is not None
    assert refreshed.attempts == 2


@pytest.mark.asyncio
@pytest.mark.integration
async def test_permanent_failure_is_not_reclaimable(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="invalid-audio",
        job_type="transcribe",
    )
    await db.commit()
    token = await repo.claim_job(job.id)
    assert token is not None
    assert await repo.finish_job(
        job.id, claim_token=token, status="failed", error_code="invalid_request"
    )
    await db.commit()

    assert await repo.claim_job(job.id) is None
    assert job.id not in {item.id for item in await repo.list_recoverable_jobs()}


@pytest.mark.asyncio
@pytest.mark.integration
async def test_exhausted_running_job_is_failed_by_recovery(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="exhausted",
        job_type="transcribe",
    )
    await db.execute(
        SpeechJob.__table__.update()
        .where(SpeechJob.id == job.id)
        .values(
            status="running",
            attempts=MAX_SPEECH_JOB_ATTEMPTS,
            lease_expires_at=datetime.now(UTC) + timedelta(minutes=1),
        )
    )
    await db.commit()

    assert await repo.fail_exhausted_jobs() == 0
    await db.execute(
        SpeechJob.__table__.update()
        .where(SpeechJob.id == job.id)
        .values(
            lease_expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )
    )
    await db.commit()
    assert await repo.fail_exhausted_jobs() == 1
    await db.commit()
    await db.refresh(job)
    assert job.status == "failed" and job.error_code == "attempts_exhausted"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_lost_claim_cannot_resurrect_deleted_recording(speech_db):
    sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="stale-failure",
        job_type="transcribe",
    )
    await db.commit()
    job_id, recording_id = job.id, recording.id

    async def lose_claim(*_args):
        async with sessions.begin() as other:
            await other.execute(
                SpeechJob.__table__.update()
                .where(SpeechJob.id == job_id)
                .values(attempts=SpeechJob.attempts + 1, status="running")
            )
            await other.execute(
                SpeechRecording.__table__.update()
                .where(SpeechRecording.id == recording_id)
                .values(status="deleted", deleted_at=datetime.now(UTC))
            )
        raise SpeechError(503, "Provider unavailable", kind=SpeechErrorKind.UNAVAILABLE)

    service._transcribe_recording = lose_claim
    with pytest.raises(SpeechError):
        await service.execute_job(job_id, user.id)

    async with sessions() as other:
        current_recording = await other.get(SpeechRecording, recording_id)
        current_job = await other.get(SpeechJob, job_id)
        assert current_recording.status == "deleted"
        assert current_job.status == "running"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_recovered_reprocess_job_persists_one_revised_transcript(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    original = await repo.add_transcript(
        await repo.get_recording(recording.id, user.id),
        text="original",
        kind="original",
        status="final",
        language="en",
        provider="test",
        model="test",
        revision=1,
        processing_ms=1,
        created_by_user_id=None,
    )
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="recovered-reprocess",
        job_type="reprocess",
        parent_transcript_id=original.id,
    )
    await db.commit()
    service._transcribe_recording = AsyncMock(
        return_value=(
            SimpleNamespace(
                text="revised",
                status="final",
                language="en",
                provider="test",
                model="test",
                revision=2,
                processing_ms=1,
                segments=[],
            ),
            1000,
        )
    )

    first = await service.execute_job(job.id, user.id)
    second = await service.execute_job(job.id, user.id)

    assert first.id == second.id
    assert first.kind == "revised" and first.parent_transcript_id == original.id
    assert (
        await db.scalar(
            select(func.count())
            .select_from(SpeechTranscript)
            .where(SpeechTranscript.recording_id == recording.id)
        )
        == 2
    )
    service._transcribe_recording.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_transient_failure_retries_with_backoff_then_stops(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="transient-failure",
        job_type="transcribe",
    )
    await db.commit()
    job_id = job.id
    user_id = user.id
    service._transcribe_recording = AsyncMock(
        side_effect=SpeechError(503, "Unavailable", kind=SpeechErrorKind.UNAVAILABLE)
    )

    for attempt in range(1, MAX_SPEECH_JOB_ATTEMPTS + 1):
        with pytest.raises(SpeechError):
            await service.execute_job(job_id, user_id)
        await db.refresh(job)
        assert job.attempts == attempt
        if attempt < MAX_SPEECH_JOB_ATTEMPTS:
            assert job.status == "pending"
            assert job.next_attempt_at > datetime.now(UTC)
            assert await repo.claim_job(job_id) is None
            await db.execute(
                SpeechJob.__table__.update()
                .where(SpeechJob.id == job_id)
                .values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            await db.commit()
        else:
            assert job.status == "failed"
            assert await repo.claim_job(job_id) is None
