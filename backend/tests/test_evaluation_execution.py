from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.core.db import session
from backend.modules.ai import evaluations, jobs
from backend.modules.ai.contracts import (
    AiProviderResponse,
    AiRunCompletedEvent,
    AiUsage,
)
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.models import (
    AiEvaluationCase,
    AiEvaluationDataset,
    AiEvaluationRunItem,
    AiPromptTemplate,
    AiPromptVersion,
    AiRun,
)
from backend.modules.ai.providers import LocalHeuristicProvider
from backend.modules.ai.repository import AiRepository
from backend.modules.ai.schemas import AiStreamRequest
from backend.modules.ai.stream_routes import stream_ai_run
from backend.modules.events.models import OutboxEvent
from backend.modules.identity.models import User


@pytest.mark.asyncio
async def test_stream_preserves_provider_completed_output_without_text_deltas() -> None:
    """PERF-07: a provider that returns only a completed event must not have its
    output overwritten by the empty join of accumulated text deltas."""

    class CompletedOnlyProvider(LocalHeuristicProvider):
        async def stream_contract(self, request):
            yield AiRunCompletedEvent(
                run_id=request.metadata["run_id"],
                sequence=1,
                response=AiProviderResponse(
                    provider_key=self.key,
                    model=request.model,
                    output_text="full provider answer",
                    usage=AiUsage(input_tokens=10, output_tokens=20),
                    provider_request_id="req-1",
                ),
            )

    completed: dict = {}

    class StreamService:
        async def create_run(self, _user, **kwargs):
            return SimpleNamespace(
                id="run-1",
                model_name=kwargs["model_name"],
                input_tokens=0,
                output_tokens=0,
                provider_request_id=None,
            )

        async def complete_run(self, run, **kwargs):
            completed.update(kwargs)
            run.status = kwargs.get("status", "completed")

    class ConnectedRequest:
        async def is_disconnected(self):
            return False

    payload = AiStreamRequest(user_prompt="hello")
    with (
        patch(
            "backend.modules.ai.stream_routes.AiProviderRegistry.get",
            return_value=CompletedOnlyProvider(),
        ),
        patch("backend.modules.ai.stream_routes.AiStreamService", return_value=StreamService()),
    ):
        response = await stream_ai_run(
            payload,
            ConnectedRequest(),
            db=None,
            current_user=SimpleNamespace(id="user-1"),
            _rate_limit=None,
        )
        events = [chunk async for chunk in response.body_iterator]

    body = "".join(events)
    assert "event: run.completed" in body
    assert "full provider answer" in body
    assert completed["output_text"] == "full provider answer"
    assert completed.get("status", "completed") == "completed"


def _repo(db) -> AiRepository:
    return AiRepository(db)


@pytest.mark.asyncio
async def test_claim_evaluation_run_wins_only_once() -> None:
    """PERF-04: the conditional claim returns True for exactly one winner."""
    repo = _repo(AsyncMock())

    result = MagicMock()
    result.scalar_one_or_none.return_value = "run-1"
    repo.db.execute.return_value = result
    assert await repo.claim_evaluation_run("run-1") is True

    result.scalar_one_or_none.return_value = None
    assert await repo.claim_evaluation_run("run-1") is False

    # The claim must transition from "queued" only.
    update = repo.db.execute.call_args.args[0]
    compiled = str(update.compile(compile_kwargs={"literal_binds": True}))
    assert "ai_evaluation_runs" in compiled
    assert "queued" in compiled


@pytest.mark.asyncio
async def test_count_dataset_cases_uses_count_query() -> None:
    """PERF-09/10: job scheduling uses a single COUNT, not a full load."""
    repo = _repo(AsyncMock())
    repo.db.scalar.return_value = 42
    assert await repo.count_dataset_cases("dataset-1") == 42


@pytest.mark.asyncio
async def test_list_dataset_cases_keyset_orders_by_created_at_and_id() -> None:
    """PERF-03: keyset pagination is deterministic on (created_at, id)."""
    repo = _repo(AsyncMock())
    case = SimpleNamespace(created_at=datetime(2026, 1, 1, tzinfo=UTC), id="c-1")
    result = MagicMock()
    result.scalars.return_value.all.return_value = [case]
    repo.db.execute.return_value = result

    cases = await repo.list_dataset_cases_keyset("dataset-1", limit=200, after=None)
    assert cases == [case]

    stmt = repo.db.execute.call_args.args[0]
    compiled = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "ai_evaluation_cases" in compiled
    # First (leftmost) ordering column must be created_at.
    order_by = compiled.split("ORDER BY", 1)[1]
    assert "created_at" in order_by
    assert "id" in order_by


@pytest.mark.asyncio
async def test_dataset_pagination_has_a_unique_ordering_tiebreaker():
    repo = _repo(AsyncMock())
    with patch(
        "backend.modules.ai.repository.paginate_scalars", new_callable=AsyncMock
    ) as paginate:
        await repo.list_datasets_for_user("user")
    statement = paginate.await_args.args[1]
    sql = str(statement).split("ORDER BY", 1)[1].strip()
    assert sql == "ai_evaluation_datasets.updated_at DESC, ai_evaluation_datasets.id DESC"


# --------------------------------------------------------------------------- #
# FIX-15: real PostgreSQL integration coverage for the evaluation pipeline.
# --------------------------------------------------------------------------- #


async def _seed_evaluation(db, user_id: str):
    user = User(id=user_id, email=f"{user_id}@example.test", password_hash=user_id)
    db.add(user)
    await db.flush()
    template = AiPromptTemplate(user_id=user_id, key=f"test-{user_id}", name="test")
    dataset = AiEvaluationDataset(user_id=user_id, name="test")
    db.add_all([template, dataset])
    await db.flush()
    version = AiPromptVersion(
        prompt_template_id=template.id,
        version_number=1,
        model_name="test-model",
        user_prompt_template="question",
        system_prompt="original",
    )
    db.add(version)
    cases = [
        AiEvaluationCase(dataset_id=dataset.id, expected_output_text="answer") for _ in range(7)
    ]
    db.add_all(cases)
    await db.commit()
    return user, dataset.id, version.id, [case.id for case in cases]


@pytest_asyncio.fixture
async def evaluation_db(monkeypatch):
    url = make_url(os.environ["DATABASE_URL"])
    if url.port == 1 and url.database == "unused":
        pytest.skip("Requires migrated disposable PostgreSQL")
    engine = create_async_engine(url, pool_size=4, max_overflow=0, pool_timeout=5)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(session, "SessionLocal", sessions)
    user_id = uuid4().hex
    try:
        async with sessions() as db:
            user, dataset_id, version_id, case_ids = await _seed_evaluation(db, user_id)
            yield sessions, db, user, dataset_id, version_id, case_ids
    finally:
        try:
            async with sessions.begin() as cleanup:
                await cleanup.execute(delete(User).where(User.id == user_id))
        finally:
            await engine.dispose()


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


@pytest.mark.asyncio
@pytest.mark.integration
async def test_duplicate_evaluation_result_insertion_is_idempotent(evaluation_db):
    """The unique constraint plus ON CONFLICT must not double-count outcomes."""
    _sessions, db, user, dataset_id, version_id, case_ids = evaluation_db
    repo = AiRepository(db)
    run = await repo.create_evaluation_run(
        dataset_id=dataset_id,
        prompt_version_id=version_id,
        user_id=user.id,
        status="running",
        total_cases=1,
        passed_cases=0,
        average_score=0,
    )
    ai_run = AiRun(id=uuid4().hex, user_id=user.id, provider_key="local", model_name="test-model")
    db.add(ai_run)
    await db.commit()
    item = {
        "evaluation_run_id": run.id,
        "evaluation_case_id": case_ids[0],
        "ai_run_id": ai_run.id,
        "score": 1.0,
        "passed": True,
        "notes": "Exact text match",
    }

    assert len(await repo.create_evaluation_run_items_batch([item])) == 1
    await db.commit()
    assert await repo.create_evaluation_run_items_batch([item]) == []
    await db.commit()

    refreshed = await repo.get_evaluation_run_by_id(run.id)
    assert refreshed is not None
    assert (refreshed.attempted_cases, refreshed.successful_cases, refreshed.passed_cases) == (
        1,
        1,
        1,
    )
    assert refreshed.average_score == 1.0
    rows = await db.scalar(
        select(func.count())
        .select_from(AiEvaluationRunItem)
        .where(AiEvaluationRunItem.evaluation_run_id == run.id)
    )
    assert rows == 1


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


@pytest.mark.asyncio
@pytest.mark.integration
async def test_redelivered_running_evaluation_is_not_reexecuted(evaluation_db, monkeypatch):
    """A redelivered task cannot reclaim an already-running execution."""
    _, db, user, dataset_id, version_id, _ = evaluation_db
    run = await AiRepository(db).create_evaluation_run(
        dataset_id=dataset_id,
        prompt_version_id=version_id,
        user_id=user.id,
        status="running",
        total_cases=7,
        passed_cases=0,
        average_score=0,
    )
    await db.commit()
    calls: list = []

    async def generate(_gateway, request):
        calls.append(request)
        return AiProviderResponse(provider_key="local", model=request.model, output_text="answer")

    monkeypatch.setattr(AiModelGateway, "generate", generate)
    await evaluations.AiEvaluationService(db).execute_evaluation_run(
        evaluation_run_id=run.id,
        user_id=user.id,
        dataset_id=dataset_id,
        prompt_version_id=version_id,
    )
    assert calls == []
    await db.refresh(run)
    assert run.status == "running"


@pytest.mark.asyncio
async def test_evaluation_pending_results_stay_bounded(monkeypatch):
    """FIX-02: memory is O(page + workers + batch), never O(total cases)."""
    batch_size, concurrency = 8, 4
    monkeypatch.setattr(evaluations.settings, "AI_EVALUATION_CONCURRENCY", concurrency)
    monkeypatch.setattr(evaluations, "_EVALUATION_PERSIST_BATCH", batch_size)

    service = evaluations.AiEvaluationService(AsyncMock())
    service.repo = AsyncMock()
    run = SimpleNamespace(status="running", errored_cases=0, average_score=0.0, passed_cases=0)
    service.repo.get_evaluation_run_by_id.return_value = run

    total = 400
    cases = [SimpleNamespace(id=str(index)) for index in range(total)]
    pages = iter(
        [
            (cases[: total // 2], (datetime.now(UTC), "cursor")),
            (cases[total // 2 :], None),
        ]
    )

    async def load_page(_dataset_id, _after):
        return next(pages)

    async def execute(*, case, **_kwargs):
        return evaluations._EvaluationCaseResult(case.id, f"run-{case.id}", 1.0, True, "")

    peak_pending = 0

    async def commit_results(_run_id, batch, pending):
        nonlocal peak_pending
        peak_pending = max(peak_pending, len(pending))
        for item in batch:
            pending.pop(item.case_id, None)

    monkeypatch.setattr(evaluations, "_load_case_page", load_page)
    monkeypatch.setattr(evaluations, "_commit_results", commit_results)
    monkeypatch.setattr(service, "_execute_evaluation_case", execute)

    await service._run_evaluation_cases(
        prompt=SimpleNamespace(), dataset_id="dataset", evaluation_run_id="run"
    )

    assert run.status == "completed"
    assert peak_pending <= (2 * batch_size) + concurrency
