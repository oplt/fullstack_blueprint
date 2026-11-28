from __future__ import annotations

import logging

from backend.core.config import settings
from backend.modules.ai.repository import MAX_EVALUATION_ATTEMPTS, AiRepository
from backend.workers.async_dispatch import (
    dispatch_background_job,
    resolve_celery_task,
    run_async_in_sync_context,
)

logger = logging.getLogger(__name__)


def run_evaluation_sync(
    *,
    evaluation_run_id: str,
    user_id: str,
    dataset_id: str,
    prompt_version_id: str,
) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.ai.evaluations import AiEvaluationService  # noqa: PLC0415 - avoids import cycle

    async def _run() -> None:
        async with SessionLocal() as db:
            service = AiEvaluationService(db)
            await service.execute_evaluation_run(
                evaluation_run_id=evaluation_run_id,
                user_id=user_id,
                dataset_id=dataset_id,
                prompt_version_id=prompt_version_id,
            )

    run_async_in_sync_context(_run())


async def queue_evaluation_run(
    *,
    evaluation_run_id: str,
    user_id: str,
    dataset_id: str,
    prompt_version_id: str,
) -> None:
    payload = {
        "evaluation_run_id": evaluation_run_id,
        "user_id": user_id,
        "dataset_id": dataset_id,
        "prompt_version_id": prompt_version_id,
    }
    celery_task = resolve_celery_task("run_ai_evaluation_task")

    await dispatch_background_job(
        target=run_evaluation_sync,
        kwargs=payload,
        celery_task=celery_task,
        celery_kwargs=payload,
        queue=settings.CELERY_TASK_DEFAULT_QUEUE,
        job_name="ai-evaluation",
    )
    logger.info(
        "Queued AI evaluation run %s for dataset=%s user=%s",
        evaluation_run_id,
        dataset_id,
        user_id,
    )


async def enqueue_evaluation_event(db, run) -> None:
    from backend.modules.events.domain import DomainEvent  # noqa: PLC0415
    from backend.modules.events.service import OutboxService  # noqa: PLC0415

    await OutboxService(db).enqueue(
        DomainEvent(
            event_type="ai.evaluation.queued.v1",
            aggregate_type="ai_evaluation_run",
            aggregate_id=run.id,
            producer="ai",
            dedupe_key=f"evaluation:{run.id}:{run.execution_attempts}",
            payload={
                "evaluation_run_id": run.id,
                "user_id": run.user_id,
                "dataset_id": run.dataset_id,
                "prompt_version_id": run.prompt_version_id,
            },
        )
    )


async def publish_evaluation_event(event) -> None:
    if not settings.AI_ENABLED:
        raise RuntimeError("AI is disabled")
    await queue_evaluation_run(**event.payload)


async def recover_evaluations(db) -> None:
    from datetime import UTC, datetime, timedelta  # noqa: PLC0415

    from sqlalchemy import select  # noqa: PLC0415

    from backend.modules.ai.models import AiEvaluationRun  # noqa: PLC0415

    now = datetime.now(UTC)
    await AiRepository(db).expire_stale_runs(
        now - timedelta(seconds=max(300, settings.AI_REQUEST_TIMEOUT_SECONDS * 2))
    )
    runs = await db.scalars(
        select(AiEvaluationRun)
        .where(
            AiEvaluationRun.status == "running",
            AiEvaluationRun.lease_expires_at < now,
        )
        .limit(100)
        .with_for_update(skip_locked=True)
    )
    for run in runs:
        if run.execution_attempts >= MAX_EVALUATION_ATTEMPTS:
            run.status, run.completed_at = "failed", now
        else:
            run.status = "queued"
            await enqueue_evaluation_event(db, run)
    await db.commit()
