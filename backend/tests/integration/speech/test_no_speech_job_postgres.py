"""A terminal no-speech result does not publish an analysis trigger."""

from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.modules.events.models import OutboxEvent
from backend.modules.meetings.models import Meeting
from backend.modules.meetings.service import MeetingsService
from backend.modules.speech import jobs as speech_jobs
from backend.modules.speech.models import SpeechJob, SpeechRecording, SpeechTranscript
from backend.modules.speech.provider import SpeechError, SpeechErrorKind
from backend.tests.fixtures.speech import seed_user_and_recording
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.mark.asyncio
@pytest.mark.integration
async def test_no_speech_fails_recording_without_transcript_or_analysis_event(
    migrated_db,  # noqa: ARG001 - fixture creates a disposable database
    monkeypatch,
):
    engine = create_async_engine(settings.DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(speech_jobs, "queue_recording_transcription", AsyncMock())
    try:
        async with sessions() as db:
            user, recording, speech = await seed_user_and_recording(db, mode="meeting")
            user_id = user.id
            await speech.upload_segment(
                recording_id=recording.id,
                user_id=user.id,
                data=b"\x1a\x45\xdf\xa3fixture",
                content_type="audio/webm",
                sequence=0,
            )
            meeting = Meeting(
                user_id=user.id, recording_id=recording.id, title="Silence", status="processing"
            )
            db.add(meeting)
            await db.commit()
            meeting_id = meeting.id
            final = await speech.finalize(recording_id=recording.id, user_id=user.id)
            assert final.job_id is not None

            async def no_speech(_recording, _user_id):
                raise SpeechError(422, "No speech detected", kind=SpeechErrorKind.NO_SPEECH)

            monkeypatch.setattr(speech, "_transcribe_recording", no_speech)
            with pytest.raises(SpeechError) as error:
                await speech.execute_job(final.job_id, user_id)
            assert error.value.kind is SpeechErrorKind.NO_SPEECH

            job = await db.get(SpeechJob, final.job_id)
            recording_row = await db.get(SpeechRecording, recording.id)
            assert job.status == "failed" and job.error_code == "no_speech"
            assert recording_row.status == "failed" and recording_row.error_code == "no_speech"
            assert (await MeetingsService(db).get(meeting_id, user_id)).status == "failed"
            transcript_count = await db.scalar(
                select(func.count())
                .select_from(SpeechTranscript)
                .where(SpeechTranscript.recording_id == recording.id)
            )
            event_count = await db.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(
                    OutboxEvent.event_type == "speech.transcript.finalized.v1",
                    OutboxEvent.aggregate_id == recording.id,
                )
            )
            assert transcript_count == event_count == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_stale_transcription_cannot_append_over_newer_transcript(
    migrated_db,  # noqa: ARG001 - fixture creates a disposable database
):
    engine = create_async_engine(settings.DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            _user, recording, speech = await seed_user_and_recording(db)
            row = await db.get(SpeechRecording, recording.id)
            fields = dict(
                recording=row,
                text="newer",
                kind="user_edit",
                status="final",
                language="en",
                provider="test",
                model="test",
                revision=1,
                processing_ms=0,
                created_by_user_id=None,
            )
            await speech.repo.add_transcript(**fields, expected_version=0)
            await db.commit()
            with pytest.raises(SpeechError, match="Transcript changed during transcription"):
                await speech.repo.add_transcript(**fields, expected_version=0)
            await db.rollback()
            await speech.repo.set_recording_status(
                recording.id,
                "failed",
                error_code="provider_failed",
                expected_transcript_version=0,
            )
            await db.commit()
            await db.refresh(row)
            assert row.status != "failed" and row.transcript_version == 1
            assert (
                await db.scalar(
                    select(func.count())
                    .select_from(SpeechTranscript)
                    .where(SpeechTranscript.recording_id == recording.id)
                )
                == 1
            )
    finally:
        await engine.dispose()
