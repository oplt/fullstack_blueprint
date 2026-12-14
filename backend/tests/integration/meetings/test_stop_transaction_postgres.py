"""Meeting stop and speech finalization share one PostgreSQL transaction."""

import asyncio
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from backend.core.config import settings
from backend.modules.meetings.models import Meeting
from backend.modules.meetings.service import MeetingsService
from backend.modules.speech import jobs as speech_jobs
from backend.modules.speech.models import SpeechJob, SpeechRecording
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.public import SpeechAccess
from backend.tests.fixtures.speech import seed_user_and_recording
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest_asyncio.fixture
async def stop_db(migrated_db):
    _config, _db = migrated_db
    engine = create_async_engine(settings.DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            yield sessions, db, []
    finally:
        await engine.dispose()


async def _recording_meeting(db, user_ids):
    user, recording, speech = await seed_user_and_recording(db, mode="meeting")
    user_ids.append(user.id)
    await speech.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=b"\x1a\x45\xdf\xa3one",
        content_type="audio/webm",
        sequence=0,
    )
    meeting = Meeting(
        user_id=user.id,
        recording_id=recording.id,
        title="Planning",
        status="recording",
    )
    db.add(meeting)
    await db.commit()
    return user, recording, meeting


@pytest.mark.asyncio
@pytest.mark.integration
async def test_stop_commits_job_and_processing_before_dispatch(stop_db, monkeypatch):
    sessions, db, user_ids = stop_db
    user, recording, meeting = await _recording_meeting(db, user_ids)

    async def fast_worker(_self, _prepared, *, user_id):
        assert user_id == user.id
        async with sessions() as worker_db:
            committed = await worker_db.get(Meeting, meeting.id)
            assert committed.status == "processing"
            assert committed.ended_at is not None
            jobs = list(
                (
                    await worker_db.scalars(
                        select(SpeechJob).where(SpeechJob.recording_id == recording.id)
                    )
                ).all()
            )
            assert len(jobs) == 1 and jobs[0].status == "pending"
            committed.status = "ready"
            await worker_db.commit()

    monkeypatch.setattr(SpeechAccess, "dispatch_finalization", fast_worker)

    response = await MeetingsService(db).stop(meeting.id, user.id)

    assert response.status == "ready"
    assert response.ended_at is not None
    duplicate = await MeetingsService(db).stop(meeting.id, user.id)
    assert duplicate.status == "ready"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_concurrent_stop_creates_one_job_and_dispatch(stop_db, monkeypatch):
    sessions, db, user_ids = stop_db
    user, recording, meeting = await _recording_meeting(db, user_ids)
    dispatch = AsyncMock()
    monkeypatch.setattr(SpeechAccess, "dispatch_finalization", dispatch)

    async def stop_once():
        async with sessions() as request_db:
            return await MeetingsService(request_db).stop(meeting.id, user.id)

    first, second = await asyncio.gather(stop_once(), stop_once())

    assert first.status == second.status == "processing"
    assert first.ended_at is not None and second.ended_at is not None
    async with sessions() as check_db:
        count = await check_db.scalar(
            select(func.count())
            .select_from(SpeechJob)
            .where(SpeechJob.recording_id == recording.id)
        )
    assert count == 1
    dispatch.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_empty_meeting_stop_returns_422_without_speech_job(stop_db):
    _sessions, db, user_ids = stop_db
    user, recording, _speech = await seed_user_and_recording(db, mode="meeting")
    user_ids.append(user.id)
    meeting = Meeting(
        user_id=user.id,
        recording_id=recording.id,
        title="Empty",
        status="recording",
    )
    db.add(meeting)
    await db.commit()

    with pytest.raises(SpeechError) as error:
        await MeetingsService(db).stop(meeting.id, user.id)

    assert error.value.status_code == 422
    await db.refresh(meeting)
    recording_row = await db.get(SpeechRecording, recording.id)
    assert meeting.status == "failed" and meeting.ended_at is not None
    assert recording_row.status == "initialized"
    count = await db.scalar(
        select(func.count()).select_from(SpeechJob).where(SpeechJob.recording_id == recording.id)
    )
    assert count == 0


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("segment_count", [1, 2])
async def test_standalone_assembly_only_preserves_job_contract(stop_db, monkeypatch, segment_count):
    _sessions, db, user_ids = stop_db
    user, recording, speech = await seed_user_and_recording(db)
    user_ids.append(user.id)
    for sequence in range(segment_count):
        await speech.upload_segment(
            recording_id=recording.id,
            user_id=user.id,
            data=b"\x1a\x45\xdf\xa3one",
            content_type="audio/webm",
            sequence=sequence,
        )
    dispatch = AsyncMock()
    monkeypatch.setattr(speech_jobs, "queue_recording_transcription", dispatch)

    result = await speech.finalize(recording_id=recording.id, user_id=user.id, transcribe=False)

    assert result.recording.status == "finalized"
    jobs = list(
        (await db.scalars(select(SpeechJob).where(SpeechJob.recording_id == recording.id))).all()
    )
    if segment_count == 1:
        assert result.job_id is None and jobs == []
        dispatch.assert_not_awaited()
    else:
        assert result.job_id == jobs[0].id and jobs[0].job_type == "assemble"
        dispatch.assert_awaited_once()
