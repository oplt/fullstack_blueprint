import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from backend.core.db import session
from backend.modules.ai import evaluations
from backend.modules.ai.repository import AiRepository
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def pipeline(monkeypatch):
    monkeypatch.setattr(evaluations.settings, "AI_EVALUATION_CONCURRENCY", 2)
    monkeypatch.setattr(evaluations, "_EVALUATION_PERSIST_BATCH", 2)
    service = evaluations.AiEvaluationService(AsyncMock(spec=AsyncSession))
    service.repo = AsyncMock(spec=AiRepository)
    run = SimpleNamespace(status="running", errored_cases=0, average_score=0.0, passed_cases=0)
    service.repo.get_evaluation_run_by_id.return_value = run
    return service, run


async def run_cases(service, count):
    cases = [SimpleNamespace(id=str(i)) for i in range(count)]
    with patch.object(evaluations, "_load_case_page", return_value=(cases, None)):
        async with asyncio.timeout(3):
            await service._run_evaluation_cases(
                prompt=SimpleNamespace(), dataset_id="dataset", evaluation_run_id="evaluation"
            )
            await service._end_evaluation_run("evaluation", status="completed")


def case_result(case):
    passed = int(case.id) % 2 == 0
    return evaluations._EvaluationCaseResult(case.id, f"run-{case.id}", float(passed), passed, "")


@pytest.mark.asyncio
async def test_commits_batches_while_workers_are_running(pipeline, monkeypatch):
    service, run = pipeline
    first_commit = asyncio.Event()
    committed = []
    batches = []

    @asynccontextmanager
    async def session_factory():
        db = AsyncMock(spec=AsyncSession)
        yield db
        db.commit.assert_awaited_once()
        committed.append(db)
        first_commit.set()

    async def insert_batch(repo, items):
        batches.append((repo.db, [item["evaluation_case_id"] for item in items]))

    async def execute(*, case, **_kwargs):
        if case.id == "2":
            await first_commit.wait()
            raise ValueError("late case failure")
        if int(case.id) > 2:
            await first_commit.wait()
        return case_result(case)

    monkeypatch.setattr(session, "SessionLocal", session_factory)
    monkeypatch.setattr(AiRepository, "create_evaluation_run_items_batch", insert_batch)
    monkeypatch.setattr(service, "_execute_evaluation_case", execute)
    await run_cases(service, 8)

    assert [db for db, _ in batches] == committed
    assert len(set(committed)) == 4
    assert service.db not in committed
    assert [len(ids) for _, ids in batches] == [2, 2, 2, 2]
    assert sorted(i for _, ids in batches for i in ids) == [str(i) for i in range(8)]
    assert run.completed_at is not None


@pytest.mark.asyncio
async def test_empty_pipeline_completes_without_opening_a_writer(pipeline, monkeypatch):
    service, run = pipeline
    monkeypatch.setattr(session, "SessionLocal", lambda: pytest.fail("unexpected writer"))
    await run_cases(service, 0)
    assert (run.status, run.passed_cases, run.average_score) == ("completed", 0, 0.0)


@pytest.mark.asyncio
async def test_writer_failure_cancels_workers_blocked_on_full_result_queue(pipeline, monkeypatch):
    service, run = pipeline
    queue_full = asyncio.Event()
    worker_cancelled = asyncio.Event()

    class ObservedQueue(asyncio.Queue):
        async def put(self, item):
            if isinstance(item, evaluations._EvaluationCaseResult) and self.full():
                queue_full.set()
            try:
                await super().put(item)
            except asyncio.CancelledError:
                if isinstance(item, evaluations._EvaluationCaseResult):
                    worker_cancelled.set()
                raise

    async def execute(*, case, **_kwargs):
        return case_result(case)

    async def fail_write(_repo, _items):
        await queue_full.wait()
        if not worker_cancelled.is_set():
            raise RuntimeError("batch write failed")

    monkeypatch.setattr(asyncio, "Queue", ObservedQueue)
    monkeypatch.setattr(service, "_execute_evaluation_case", execute)
    monkeypatch.setattr(AiRepository, "create_evaluation_run_items_batch", fail_write)
    with pytest.raises(ExceptionGroup) as error:
        await run_cases(service, 40)
    assert error.value.subgroup(RuntimeError) is not None
    assert worker_cancelled.is_set()
    assert run.status == "running"
