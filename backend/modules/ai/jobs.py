from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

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


async def enqueue_evaluation_event(db, run, *, repair_index: int | None = None) -> None:
    from backend.modules.events.domain import DomainEvent  # noqa: PLC0415
    from backend.modules.events.service import OutboxService  # noqa: PLC0415

    dedupe_key = f"evaluation:{run.id}:{run.execution_attempts}"
    if repair_index is not None:
        dedupe_key = f"{dedupe_key}:repair:{repair_index}"
    await OutboxService(db).enqueue(
        DomainEvent(
            event_type="ai.evaluation.queued.v1",
            aggregate_type="ai_evaluation_run",
            aggregate_id=run.id,
            producer="ai",
            dedupe_key=dedupe_key,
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
    # Give dispatched broker jobs 15 minutes to start before repairing legacy queued runs.
    await _repair_queued_evaluations(db, now - timedelta(minutes=15))
    await db.commit()


async def _repair_queued_evaluations(db, cutoff: datetime) -> None:
    """Repair only aged queued runs whose latest delivery is terminal."""
    from sqlalchemy import and_, func, or_, select  # noqa: PLC0415
    from sqlalchemy.orm import aliased  # noqa: PLC0415

    from backend.modules.ai.models import AiEvaluationRun  # noqa: PLC0415
    from backend.modules.events.models import OutboxEvent  # noqa: PLC0415
    from backend.modules.events.repository import OutboxRepository  # noqa: PLC0415

    candidate = aliased(OutboxEvent)
    latest_id = (
        select(candidate.id)
        .where(
            candidate.aggregate_id == AiEvaluationRun.id,
            candidate.aggregate_type == "ai_evaluation_run",
            candidate.event_type == "ai.evaluation.queued.v1",
        )
        .order_by(candidate.created_at.desc(), candidate.id.desc())
        .limit(1)
        .correlate(AiEvaluationRun)
        .scalar_subquery()
    )
    runs = list(
        await db.scalars(
            select(AiEvaluationRun)
            .join(OutboxEvent, OutboxEvent.id == latest_id)
            .where(
                AiEvaluationRun.status == "queued",
                AiEvaluationRun.created_at < cutoff,
                or_(
                    and_(
                        OutboxEvent.status == "published",
                        func.coalesce(OutboxEvent.published_at, OutboxEvent.updated_at) < cutoff,
                    ),
                    and_(OutboxEvent.status == "dead_letter", OutboxEvent.updated_at < cutoff),
                ),
            )
            .order_by(AiEvaluationRun.created_at, AiEvaluationRun.id)
            .limit(100)
            .with_for_update(of=AiEvaluationRun, skip_locked=True)
        )
    )
    states = await OutboxRepository(db).latest_delivery_states(
        event_type="ai.evaluation.queued.v1",
        aggregate_type="ai_evaluation_run",
        aggregate_ids=[run.id for run in runs],
    )
    for run in runs:
        state = states.get(run.id)
        if state is None:
            continue
        status, terminal_at, delivery_count = state
        if (
            status not in {"published", "dead_letter"}
            or terminal_at is None
            or terminal_at > cutoff
        ):
            continue
        if (
            run.execution_attempts >= MAX_EVALUATION_ATTEMPTS
            or delivery_count >= MAX_EVALUATION_ATTEMPTS
        ):
            run.status, run.completed_at = "failed", datetime.now(UTC)
        else:
            await enqueue_evaluation_event(db, run, repair_index=delivery_count)
