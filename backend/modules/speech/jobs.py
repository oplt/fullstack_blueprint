"""Background entrypoints for durable speech transcription."""

from __future__ import annotations

import logging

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
    idempotency_key: str | None = None,
    reprocess: bool = False,
) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.speech.service import SpeechService  # noqa: PLC0415 - avoids import cycle

    async def _run() -> None:
        async with SessionLocal() as db:
            await SpeechService(db).transcribe(
                recording_id=recording_id,
                user_id=user_id,
                idempotency_key=idempotency_key,
                reprocess=reprocess,
            )

    try:
        logger.info("Speech transcription started recording=%s user=%s", recording_id, user_id)
        run_async_in_sync_context(_run())
        logger.info("Speech transcription completed recording=%s user=%s", recording_id, user_id)
    except Exception:
        logger.exception("Speech transcription failed recording=%s user=%s", recording_id, user_id)
        raise


async def queue_recording_transcription(
    *,
    recording_id: str,
    user_id: str,
    idempotency_key: str | None = None,
    reprocess: bool = False,
) -> None:
    payload: dict[str, str | bool] = {
        "recording_id": recording_id,
        "user_id": user_id,
        "reprocess": reprocess,
    }
    if idempotency_key:
        payload["idempotency_key"] = idempotency_key
    task = resolve_celery_task("transcribe_speech_recording_task")
    await dispatch_background_job(task, payload)
