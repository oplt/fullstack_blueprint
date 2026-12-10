from __future__ import annotations

from types import SimpleNamespace

import pytest
from backend.core.config import settings
from backend.core.db.session import aggregate_connection_budget
from backend.modules.ai.contracts import (
    AiProviderResponse,
    AiUsage,
)
from backend.modules.ai.repository import AiRepository
from backend.modules.ai.runs import AiRunService, ResolvedPrompt
from backend.modules.events.domain import DomainEvent
from backend.modules.events.models import OutboxEvent
from backend.modules.events.service import OutboxService
from sqlalchemy import delete, event, func, select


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
async def test_database_connection_released_during_provider_call(evaluation_db):
    """The provider call must not hold a pooled connection or transaction."""
    sessions, db, user, _dataset_id, version_id, _ = evaluation_db
    repo = AiRepository(db)
    version = await repo.get_prompt_version(version_id)
    assert version is not None
    template = await repo.get_prompt_template_for_user(user.id, version.prompt_template_id)
    assert template is not None
    prompt = ResolvedPrompt.from_version(template, version)
    engine = sessions.kw["bind"]
    checked_out: list[int] = []

    async def generate(_request):
        checked_out.append(engine.sync_engine.pool.checkedout())
        # With pool_size=4, a leaked connection would not fail this query, but
        # checkedout()==0 proves the main session released it before the call.
        async with sessions() as probe:
            assert await probe.scalar(select(1)) == 1
        return AiProviderResponse(
            provider_key="local",
            model=prompt.model_name,
            output_text="ok",
            usage=AiUsage(input_tokens=1, output_tokens=1),
        )

    service = AiRunService(db)
    service.gateway = SimpleNamespace(generate=generate)
    result = await service.run_resolved_prompt(
        prompt,
        variables={},
        retrieval_query=None,
        document_ids=[],
        top_k=1,
        review_required=False,
    )

    assert checked_out == [0]
    assert result.status == "completed"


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


@pytest.mark.integration
def test_aggregate_connection_budget_is_within_limit(record_property):
    """API replicas plus prefork workers must fit the configured DB budget."""
    budget = aggregate_connection_budget()
    record_property("connection_total", budget["total"])
    record_property("connection_total_with_reserve", budget["total_with_reserve"])
    record_property("connection_budget", budget["budget"])
    record_property("connection_headroom", budget["headroom"])
    assert budget["api_per_process"] == settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW
    assert budget["worker_per_process"] == (
        settings.DB_WORKER_POOL_SIZE + settings.DB_WORKER_MAX_OVERFLOW
    )
    assert budget["headroom"] == budget["budget"] - budget["total_with_reserve"]
    assert budget["within_budget"] is True
