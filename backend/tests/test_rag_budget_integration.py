"""Exercise aggregate branch admission against a real PostgreSQL pool."""

# ruff: noqa: F811
import asyncio

import pytest
from sqlalchemy import text

from backend.core.config import settings
from backend.modules.rag.retrieval import RetrievalService
from backend.tests.rag.pgvector_benchmark import measure_pgvector_search
from backend.tests.test_evaluation_execution import evaluation_db  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.integration
async def test_pgvector_benchmark_executes_explain_with_typed_vector(evaluation_db):
    _, db, user, *_ = evaluation_db
    report = await measure_pgvector_search(
        db,
        queries=[[1.0] + [0.0] * 1535],
        user_id=user.id,
        document_ids=None,
        index_revision_ids=None,
    )
    assert report["sample_count"] == 1
    assert report["plans"][0][0]["Plan"]["Node Type"] == "Limit"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_concurrent_retrieval_branches_release_capacity_and_sessions(
    evaluation_db, monkeypatch
):
    sessions, db, *_ = evaluation_db
    monkeypatch.setattr(settings, "DB_POOL_SIZE", 2)
    monkeypatch.setattr(settings, "DB_MAX_OVERFLOW", 0)
    monkeypatch.setattr(settings, "DB_WORKER_POOL_SIZE", 2)
    monkeypatch.setattr(settings, "DB_WORKER_MAX_OVERFLOW", 0)
    active = peak = 0
    entered, release = asyncio.Event(), asyncio.Event()

    async def retrieve():
        nonlocal active, peak
        async with sessions() as parent:
            service = RetrievalService(parent)
            async with service._database_branch() as branch:
                assert branch is not parent
                assert not parent.in_transaction()
                assert await branch.scalar(text("SELECT 1")) == 1
                active += 1
                peak = max(peak, active)
                entered.set()
                try:
                    await release.wait()
                finally:
                    active -= 1

    tasks = [asyncio.create_task(retrieve()) for _ in range(12)]
    try:
        async with asyncio.timeout(5):
            await entered.wait()
            assert peak == 1
            tasks[0].cancel()
            await asyncio.gather(tasks[0], return_exceptions=True)
            release.set()
            await asyncio.gather(*tasks[1:])
        assert peak == 1 and active == 0
        assert db.bind.pool.checkedout() == 0
        async with sessions() as probe:
            assert await probe.scalar(text("SELECT 1")) == 1
    finally:
        release.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
