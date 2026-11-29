"""Background entrypoints for durable speech transcription."""

from __future__ import annotations

import logging

from backend.core.config import settings
from backend.workers.async_dispatch import (
    dispatch_background_job,
    resolve_celery_task,
    run_async_in_sync_context,
)

logger = logging.getLogger(__name__)


def transcribe_recording_sync(
    *,
    recording_id: str,
    user_id: str,
    job_id: str,
) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.speech.service import SpeechService  # noqa: PLC0415 - avoids import cycle

    async def _run() -> None:
        async with SessionLocal() as db:
            await SpeechService(db).execute_job(job_id, user_id)

    try:
        logger.info(
            "Speech transcription started recording=%s user=%s job=%s",
            recording_id,
            user_id,
            job_id,
        )
        run_async_in_sync_context(_run())
        logger.info(
            "Speech transcription completed recording=%s user=%s job=%s",
            recording_id,
            user_id,
            job_id,
        )
    except Exception:
        logger.exception(
            "Speech transcription failed recording=%s user=%s job=%s",
            recording_id,
            user_id,
            job_id,
        )
        raise


async def queue_recording_transcription(
    *,
    recording_id: str,
    user_id: str,
    job_id: str,
    queue: str | None = None,
) -> None:
    payload: dict[str, str | bool] = {
        "recording_id": recording_id,
        "user_id": user_id,
        "job_id": job_id,
    }
    task = resolve_celery_task("transcribe_speech_recording_task")
    await dispatch_background_job(
        target=transcribe_recording_sync,
        kwargs=payload,
        celery_task=task,
        celery_kwargs=payload,
        queue=queue or settings.CELERY_SPEECH_TRANSCRIBE_QUEUE,
        job_name="speech-transcription",
        task_id=job_id,
    )


def recover_speech_jobs_sync(*, limit: int = 100) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.speech.repository import SpeechRepository  # noqa: PLC0415

    async def _run() -> None:
        async with SessionLocal() as db:
            repo = SpeechRepository(db)
            await repo.fail_exhausted_jobs(limit=limit)
            await db.commit()
            jobs = await repo.list_recoverable_jobs(limit=limit)
            records = {
                job.recording_id: await repo.get_recording_unscoped(job.recording_id)
                for job in jobs
            }
            pending = []
            for job in jobs:
                recording = records[job.recording_id]
                mode = recording.mode if recording is not None else "dictation"
                pending.append((job.id, job.recording_id, job.user_id, mode))
            await db.rollback()
        for job_id, recording_id, user_id, mode in pending:
            try:
                await queue_recording_transcription(
                    recording_id=recording_id,
                    user_id=user_id,
                    job_id=job_id,
                    queue=settings.CELERY_SPEECH_MEETINGS_QUEUE
                    if mode == "meeting"
                    else settings.CELERY_SPEECH_TRANSCRIBE_QUEUE,
                )
            except Exception:
                logger.exception("Speech job recovery dispatch failed job=%s", job_id)

    run_async_in_sync_context(_run())


def enforce_speech_retention_sync(*, limit: int = 100) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.speech.repository import SpeechRepository  # noqa: PLC0415
    from backend.modules.speech.service import SpeechService  # noqa: PLC0415

    async def _run() -> None:
        async with SessionLocal() as db:
            repo = SpeechRepository(db)
            expired = await repo.list_expired_recordings(limit=limit)
            targets = [
                (item.id, item.user_id, item.organization_id, item.retention, item.status)
                for item in expired
            ]
            transcript_targets = [
                (item.id, item.user_id, item.organization_id)
                for item in await repo.list_expired_transcript_recordings(limit=limit)
            ]
            await db.rollback()
        for recording_id, user_id, organization_id, retention, status in targets:
            try:
                async with SessionLocal() as db:
                    service = SpeechService(db)
                    if retention == "standard" and status not in {
                        "initialized",
                        "recording",
                        "queued",
                        "transcribing",
                    }:
                        await service.expire_audio(recording_id, user_id, organization_id)
                    else:
                        await service.delete_recording(recording_id, user_id, organization_id)
            except Exception:
                logger.exception("Speech retention deletion failed recording=%s", recording_id)
        for recording_id, user_id, organization_id in transcript_targets:
            try:
                async with SessionLocal() as db:
                    await SpeechService(db).expire_transcripts(
                        recording_id, user_id, organization_id
                    )
            except Exception:
                logger.exception("Transcript retention failed recording=%s", recording_id)

    run_async_in_sync_context(_run())


def process_speech_deletion_targets_sync(*, limit: int = 100) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.speech.service import SpeechService  # noqa: PLC0415

    async def _run() -> None:
        async with SessionLocal() as db:
            await SpeechService(db).process_deletion_targets(limit=limit)

    run_async_in_sync_context(_run())
