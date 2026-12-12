from __future__ import annotations

import asyncio

import pytest
from backend.modules.ai.repository import AiRepository
from backend.modules.events.domain import DomainEvent
from backend.modules.events.models import OutboxEvent
from backend.modules.events.service import OutboxService
from sqlalchemy import delete, event, func, select


@pytest.mark.asyncio
@pytest.mark.integration
async def test_concurrent_evaluation_claims_have_exactly_one_winner(evaluation_db):
    """Two workers racing for the same queued run must not both execute it."""
    sessions, db, user, dataset_id, version_id, _ = evaluation_db
    run = await AiRepository(db).create_evaluation_run(
        dataset_id=dataset_id,
        prompt_version_id=version_id,
        user_id=user.id,
        status="queued",
        total_cases=7,
        passed_cases=0,
        average_score=0,
    )
    await db.commit()
    run_id = run.id

    async def claim() -> bool:
        async with sessions() as competing:
            won = await AiRepository(competing).claim_evaluation_run(run_id)
            await competing.commit()
            return won

    outcomes = await asyncio.gather(claim(), claim())
    assert sorted(outcomes) == [False, True]
    await db.refresh(run)
    assert run.status == "running"


async def _new_run(
    repo: AiRepository,
    *,
    user_id: str,
    dataset_id: str,
    version_id: str,
    status: str = "queued",
    total_cases: int = 0,
    **extra,
):
    return await repo.create_evaluation_run(
        dataset_id=dataset_id,
        prompt_version_id=version_id,
        user_id=user_id,
        status=status,
        total_cases=total_cases,
        passed_cases=0,
        average_score=0,
        **extra,
    )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_single_claim_query_count_and_broker_depth(evaluation_db, record_property):
    """A claim stays a single statement; outbox depth is observable."""
    sessions, db, user, dataset_id, version_id, _ = evaluation_db
    repo = AiRepository(db)
    run = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="queued",
    )
    await db.commit()

    queries = {"count": 0}

    def before_execute(*_args):
        queries["count"] += 1

    async with sessions() as competing:
        engine = competing.bind.sync_engine
        event.listen(engine, "before_cursor_execute", before_execute)
        try:
            won = await AiRepository(competing).claim_evaluation_run(run.id, owner="counter")
            await competing.commit()
        finally:
            event.remove(engine, "before_cursor_execute", before_execute)
    assert won is True
    record_property("claim_sql_queries", queries["count"])
    assert queries["count"] <= 3

    before_depth = int(
        await db.scalar(
            select(func.count()).select_from(OutboxEvent).where(OutboxEvent.status == "pending")
        )
        or 0
    )
    outbox = OutboxService(db)
    for index in range(3):
        await outbox.enqueue(
            DomainEvent(
                event_type="fix15.depth.probe.v1",
                aggregate_type="fix15",
                aggregate_id=f"probe-{index}",
                producer="fix15-test",
            )
        )
    await db.commit()
    after_depth = int(
        await db.scalar(
            select(func.count()).select_from(OutboxEvent).where(OutboxEvent.status == "pending")
        )
        or 0
    )
    record_property("broker_queue_depth_before", before_depth)
    record_property("broker_queue_depth_after", after_depth)
    assert after_depth >= before_depth + 3
    await db.execute(delete(OutboxEvent).where(OutboxEvent.event_type == "fix15.depth.probe.v1"))
    await db.commit()
