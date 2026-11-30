from __future__ import annotations

import asyncio
import resource
from time import perf_counter
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.modules.ai.repository import AiRepository
from backend.modules.rag.repository import RagRepository
from sqlalchemy import select


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = round((percentile / 100) * (len(ordered) - 1))
    return ordered[max(0, min(len(ordered) - 1, index))]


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
async def test_evaluation_claim_latency_and_throughput(evaluation_db, record_property):
    """Concurrent claim latency stays bounded while exactly one wins per run."""
    sessions, db, user, dataset_id, version_id, _ = evaluation_db
    repo = AiRepository(db)
    run_ids = []
    for _ in range(20):
        run = await _new_run(
            repo,
            user_id=user.id,
            dataset_id=dataset_id,
            version_id=version_id,
            status="queued",
            total_cases=1,
        )
        run_ids.append(run.id)
    await db.commit()

    async def claim(run_id: str) -> tuple[bool, float]:
        async with sessions() as competing:
            started = perf_counter()
            won = await AiRepository(competing).claim_evaluation_run(run_id, owner=uuid4().hex)
            await competing.commit()
            return won, perf_counter() - started

    async def contend(run_id: str):
        return await asyncio.gather(*(claim(run_id) for _ in range(4)))

    started = perf_counter()
    outcomes = await asyncio.gather(*(contend(run_id) for run_id in run_ids))
    elapsed = perf_counter() - started
    latencies = [latency for group in outcomes for _won, latency in group]
    for group in outcomes:
        assert sum(won for won, _ in group) == 1

    p50 = _percentile(latencies, 50)
    p95 = _percentile(latencies, 95)
    p99 = _percentile(latencies, 99)
    throughput = len(run_ids) / max(elapsed, 1e-6)
    record_property("claim_p50_ms", round(p50 * 1000, 2))
    record_property("claim_p95_ms", round(p95 * 1000, 2))
    record_property("claim_p99_ms", round(p99 * 1000, 2))
    record_property("claim_runs_per_second", round(throughput, 2))
    assert p99 < 1.0
    assert throughput > 5


@pytest.mark.asyncio
@pytest.mark.integration
async def test_batch_insert_latency_event_loop_lag_and_resources(evaluation_db, record_property):
    """Batched persistence stays responsive under real DB load."""
    sessions, db, user, dataset_id, version_id, case_ids = evaluation_db
    repo = AiRepository(db)
    runs = [
        await _new_run(
            repo,
            user_id=user.id,
            dataset_id=dataset_id,
            version_id=version_id,
            status="queued",
            total_cases=len(case_ids),
        )
        for _ in range(24)
    ]
    await db.commit()
    run_ids = [run.id for run in runs]

    lag_samples: list[float] = []
    monitoring = True

    async def monitor():
        while monitoring:
            before = perf_counter()
            await asyncio.sleep(0.01)
            lag_samples.append(max(0.0, (perf_counter() - before) - 0.01))

    monitor_task = asyncio.create_task(monitor())
    latencies: list[float] = []

    async def insert(run_id: str):
        async with sessions() as writer:
            items = [
                {
                    "evaluation_run_id": run_id,
                    "evaluation_case_id": case_id,
                    "ai_run_id": None,
                    "score": 0.0,
                    "passed": False,
                    "notes": "load test",
                    "execution_issue": "errored",
                }
                for case_id in case_ids
            ]
            started = perf_counter()
            await AiRepository(writer).create_evaluation_run_items_batch(items)
            await writer.commit()
            latencies.append(perf_counter() - started)

    try:
        await asyncio.gather(*(insert(run_id) for run_id in run_ids))
    finally:
        monitoring = False
        await monitor_task

    p50 = _percentile(latencies, 50)
    p95 = _percentile(latencies, 95)
    p99 = _percentile(latencies, 99)
    max_lag = max(lag_samples or [0.0])
    peak_rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    cpu_seconds = resource.getrusage(resource.RUSAGE_SELF).ru_utime
    record_property("batch_p50_ms", round(p50 * 1000, 2))
    record_property("batch_p95_ms", round(p95 * 1000, 2))
    record_property("batch_p99_ms", round(p99 * 1000, 2))
    record_property("event_loop_max_lag_ms", round(max_lag * 1000, 2))
    record_property("peak_rss_kb", peak_rss_kb)
    record_property("cpu_seconds", round(cpu_seconds, 2))
    assert p99 < 2.0
    assert max_lag < 0.5


@pytest.mark.asyncio
@pytest.mark.integration
async def test_pool_checkout_and_rag_retrieval_latency(evaluation_db, record_property):
    """Pool checkout and concurrent scoped RAG reads stay bounded."""
    sessions, _db, user, _dataset_id, _version_id, _case_ids = evaluation_db
    checkout_latencies: list[float] = []
    rag_latencies: list[float] = []

    async def checkout() -> None:
        started = perf_counter()
        async with sessions() as probe:
            assert await probe.scalar(select(1)) == 1
        checkout_latencies.append(perf_counter() - started)

    async def rag_lookup() -> None:
        async with sessions() as reader:
            started = perf_counter()
            rows = await RagRepository(reader).get_chunks_by_ids_for_scope(
                ["missing-chunk"],
                user_id=user.id,
                project_id=None,
                document_ids=None,
            )
            rag_latencies.append(perf_counter() - started)
        assert rows == []

    await asyncio.gather(*(checkout() for _ in range(32)))
    await asyncio.gather(*(rag_lookup() for _ in range(20)))

    checkout_p99 = _percentile(checkout_latencies, 99)
    rag_p99 = _percentile(rag_latencies, 99)
    record_property("pool_checkout_p99_ms", round(checkout_p99 * 1000, 2))
    record_property("rag_retrieval_p99_ms", round(rag_p99 * 1000, 2))
    assert checkout_p99 < settings.DB_POOL_TIMEOUT
    assert rag_p99 < 1.0
