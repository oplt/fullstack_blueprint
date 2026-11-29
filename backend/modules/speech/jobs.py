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
    reprocess: bool = False,
) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.speech.service import SpeechService  # noqa: PLC0415 - avoids import cycle

    async def _run() -> None:
        async with SessionLocal() as db:
            await SpeechService(db).execute_job(job_id, user_id, reprocess=reprocess)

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
    reprocess: bool = False,
) -> None:
    payload: dict[str, str | bool] = {
        "recording_id": recording_id,
        "user_id": user_id,
        "job_id": job_id,
        "reprocess": reprocess,
    }
    task = resolve_celery_task("transcribe_speech_recording_task")
    await dispatch_background_job(
        target=transcribe_recording_sync,
        kwargs=payload,
        celery_task=task,
        celery_kwargs=payload,
        queue=settings.CELERY_SPEECH_TRANSCRIBE_QUEUE,
        job_name="speech-transcription",
        task_id=job_id,
    )


def recover_speech_jobs_sync(*, limit: int = 100) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.speech.repository import SpeechRepository  # noqa: PLC0415

    async def _run() -> None:
        async with SessionLocal() as db:
            jobs = await SpeechRepository(db).list_recoverable_jobs(limit=limit)
            pending = [(job.id, job.recording_id, job.user_id) for job in jobs]
            await db.rollback()
        for job_id, recording_id, user_id in pending:
            try:
                await queue_recording_transcription(
                    recording_id=recording_id,
                    user_id=user_id,
                    job_id=job_id,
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
            targets = [(item.id, item.user_id) for item in expired]
            await db.rollback()
        for recording_id, user_id in targets:
            try:
                async with SessionLocal() as db:
                    await SpeechService(db).delete_recording(recording_id, user_id)
            except Exception:
                logger.exception("Speech retention deletion failed recording=%s", recording_id)

    run_async_in_sync_context(_run())
