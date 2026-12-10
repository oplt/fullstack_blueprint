from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from backend.modules.ai import evaluations, jobs
from backend.modules.events.models import OutboxEvent
from backend.modules.events.service import OutboxService
from sqlalchemy import delete, select


@pytest.mark.asyncio
@pytest.mark.integration
async def test_broker_unavailability_leaves_durable_outbox_event(evaluation_db, monkeypatch):
    """Queueing commits the run and event without contacting the broker."""
    _, db, user, dataset_id, version_id, _ = evaluation_db
    publish = AsyncMock(side_effect=RuntimeError("broker unavailable"))
    monkeypatch.setattr(jobs, "queue_evaluation_run", publish)
    run = await evaluations.AiEvaluationService(db).queue_evaluation(user, dataset_id, version_id)
    publish.assert_not_awaited()
    event = await db.scalar(select(OutboxEvent).where(OutboxEvent.aggregate_id == run.id))
    assert event is not None and event.status == "pending"
    assert run.status == "queued" and run.completed_at is None
    await db.execute(delete(OutboxEvent).where(OutboxEvent.aggregate_id == run.id))
    await db.commit()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_outbox_publish_failure_is_retained_for_retry(evaluation_db):
    """A broker publication failure must preserve the event with an error."""
    _, db, user, dataset_id, version_id, _ = evaluation_db
    run = await evaluations.AiEvaluationService(db).queue_evaluation(user, dataset_id, version_id)
    run_id = run.id
    event = await db.scalar(
        select(OutboxEvent).where(
            OutboxEvent.event_type == "ai.evaluation.queued.v1",
            OutboxEvent.aggregate_id == run_id,
        )
    )
    assert event is not None and event.status == "pending"
    event_id = event.id

    async def unavailable(_event):
        raise RuntimeError("broker unavailable")

    delivered = await OutboxService(db).publish_pending(
        {"ai.evaluation.queued.v1": unavailable}, limit=1000
    )
    assert delivered == 0
    failed = await db.scalar(select(OutboxEvent).where(OutboxEvent.id == event_id))
    assert failed is not None
    assert failed.status == "pending"
    assert failed.attempts == 1
    assert failed.last_error == "RuntimeError"
    await db.execute(delete(OutboxEvent).where(OutboxEvent.aggregate_id == run_id))
    await db.commit()
