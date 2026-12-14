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
    del recording_id  # The task payload retains the recording for broker compatibility.
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.speech.service import SpeechService  # noqa: PLC0415 - avoids import cycle

    async def _run() -> None:
        async with SessionLocal() as db:
            await SpeechService(db).execute_job(job_id, user_id)

    run_async_in_sync_context(_run())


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
    target_queue = queue or settings.CELERY_SPEECH_TRANSCRIBE_QUEUE
    fields = {"recording_id": recording_id, "job_id": job_id, "queue": target_queue}
    logger.info(
        "speech_job_dispatch_attempt", extra={"event": "speech_job_dispatch_attempt", **fields}
    )
    await dispatch_background_job(
        target=transcribe_recording_sync,
        kwargs=payload,
        celery_task=task,
        celery_kwargs=payload,
        queue=target_queue,
        job_name="speech-transcription",
        task_id=job_id,
    )
    logger.info("speech_job_dispatched", extra={"event": "speech_job_dispatched", **fields})


async def recover_speech_jobs(*, limit: int = 100) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.speech.repository import SpeechRepository  # noqa: PLC0415

    async with SessionLocal() as db:
        repo = SpeechRepository(db)
        exhausted = await repo.fail_exhausted_jobs(limit=limit)
        if exhausted:
            from backend.core.observability import prometheus_metrics  # noqa: PLC0415 - worker metric

            prometheus_metrics.speech_exhausted_jobs_total.inc(exhausted)
        await db.commit()
        jobs = await repo.list_recoverable_jobs(limit=limit)
        modes = await repo.recording_modes_for_recovery({job.recording_id for job in jobs})
        pending = []
        for job in jobs:
            mode = modes.get(job.recording_id)
            if mode is None:
                continue  # Recording was deleted after the recoverable-job query.
            pending.append((job.id, job.recording_id, job.user_id, mode))
        await db.rollback()
    for job_id, recording_id, user_id, mode in pending:
        failed = False
        try:
            await queue_recording_transcription(
                recording_id=recording_id,
                user_id=user_id,
                job_id=job_id,
                queue=settings.CELERY_SPEECH_MEETINGS_QUEUE
                if mode == "meeting"
                else settings.CELERY_SPEECH_TRANSCRIBE_QUEUE,
            )
        except Exception as exc:
            failed = True
            from backend.core.observability import prometheus_metrics  # noqa: PLC0415 - worker metric

            prometheus_metrics.speech_dispatch_failures_total.inc()
            logger.error(
                "speech_job_recovery_dispatch_failed",
                extra={
                    "event": "speech_job_recovery_dispatch_failed",
                    "job_id": job_id,
                    "recording_id": recording_id,
                    "error_type": type(exc).__name__,
                },
            )
        async with SessionLocal() as db:
            await SpeechRepository(db).record_dispatch_outcome(job_id, failed=failed)
            await db.commit()
        if not failed:
            from backend.core.observability import prometheus_metrics  # noqa: PLC0415 - worker metric

            prometheus_metrics.speech_recovered_jobs_total.inc()
            logger.info(
                "speech_job_recovered",
                extra={
                    "event": "speech_job_recovered",
                    "job_id": job_id,
                    "recording_id": recording_id,
                    "outcome": "dispatched",
                },
            )


def recover_speech_jobs_sync(*, limit: int = 100) -> None:
    run_async_in_sync_context(recover_speech_jobs(limit=limit))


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
