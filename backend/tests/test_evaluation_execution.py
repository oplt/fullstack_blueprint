from __future__ import annotations

import asyncio
import os
import resource
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import delete, event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.core.config import settings
from backend.core.db import session
from backend.core.db.session import aggregate_connection_budget
from backend.modules.ai import evaluations, jobs
from backend.modules.ai.contracts import (
    AiProviderResponse,
    AiRunCompletedEvent,
    AiTextDeltaEvent,
    AiUsage,
)
from backend.modules.ai.errors import AiProviderError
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
from backend.modules.ai.repository import MAX_EVALUATION_ATTEMPTS, AiRepository
from backend.modules.ai.runs import AiRunService, ResolvedPrompt
from backend.modules.ai.schemas import AiStreamRequest
from backend.modules.ai.stream_routes import stream_ai_run
from backend.modules.ai.streaming import AiStreamingService
from backend.modules.events.domain import DomainEvent
from backend.modules.events.models import OutboxEvent
from backend.modules.events.service import OutboxService
from backend.modules.identity.models import User
from backend.modules.rag.repository import RagRepository


@pytest.mark.asyncio
async def test_stream_preserves_provider_completed_output_without_text_deltas() -> None:
    """PERF-07: a provider that returns only a completed event must not have its
    output overwritten by the empty join of accumulated text deltas."""

    class CompletedOnlyProvider(LocalHeuristicProvider):
        key = "openai_compatible"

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
        async def ensure_conversation(self, _user, _conversation_id, **_kwargs):
            return SimpleNamespace(id="conv-1")

        async def validate_voice_sources(self, _user_id, _history):
            return None

        async def validate_voice_source(self, _user_id, _recording_id, _transcript_id):
            return None

        async def persist_message(self, **_kwargs):
            return SimpleNamespace(id="msg-1")

        async def create_run(self, _user, **kwargs):
            return SimpleNamespace(
                id="run-1",
                user_id="user-1",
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
        patch.object(settings, "AI_DEFAULT_PROVIDER", "openai_compatible"),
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
    await db.execute(delete(OutboxEvent).where(OutboxEvent.aggregate_id == run.id))
    await db.commit()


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


# --------------------------------------------------------------------------- #
# FIX-15 (extended): real PostgreSQL recovery, cancellation, budget and
# performance validation.
# --------------------------------------------------------------------------- #


def _alembic_head() -> str:
    config = AlembicConfig(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    return ScriptDirectory.from_config(config).get_current_head()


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
async def test_database_schema_matches_alembic_head(evaluation_db):
    """The live schema must be at the repository head with eval constraints."""
    _, db, *_ = evaluation_db
    head = _alembic_head()
    current = await db.scalar(text("SELECT version_num FROM alembic_version"))
    assert current == head

    constraints = set(
        await db.scalars(
            text(
                "SELECT conname FROM pg_constraint WHERE conname IN "
                "('uq_ai_evaluation_run_item_case', 'ck_ai_evaluation_item_issue')"
            )
        )
    )
    assert constraints == {
        "uq_ai_evaluation_run_item_case",
        "ck_ai_evaluation_item_issue",
    }
    columns = set(
        await db.scalars(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'ai_evaluation_runs'"
            )
        )
    )
    assert {"lease_expires_at", "execution_owner", "execution_attempts"} <= columns


@pytest.mark.asyncio
@pytest.mark.integration
async def test_worker_crash_recovery_reclaims_only_expired_leases(evaluation_db):
    """A dead worker's expired lease is reclaimable; a live lease is not."""
    _, db, user, dataset_id, version_id, _ = evaluation_db
    repo = AiRepository(db)
    now = datetime.now(UTC)
    expired = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="running",
        execution_owner="dead-worker",
        lease_expires_at=now - timedelta(seconds=30),
        execution_attempts=1,
    )
    alive = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="running",
        execution_owner="live-worker",
        lease_expires_at=now + timedelta(minutes=5),
        execution_attempts=1,
    )
    await db.commit()

    assert await repo.claim_evaluation_run(expired.id, owner="recovered") is True
    await db.commit()
    assert await repo.claim_evaluation_run(alive.id, owner="intruder") is False
    await db.commit()

    recovered = await repo.get_evaluation_run_by_id(expired.id)
    assert recovered is not None
    assert (recovered.status, recovered.execution_owner, recovered.execution_attempts) == (
        "running",
        "recovered",
        2,
    )
    assert await repo.owns_evaluation_run(expired.id, "dead-worker") is False
    assert await repo.owns_evaluation_run(expired.id, "recovered") is True

    maxed = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="running",
        execution_owner="old",
        lease_expires_at=now - timedelta(seconds=30),
        execution_attempts=MAX_EVALUATION_ATTEMPTS,
    )
    await db.commit()
    assert await repo.claim_evaluation_run(maxed.id, owner="too-late") is False


@pytest.mark.asyncio
@pytest.mark.integration
async def test_retry_resumes_only_unprocessed_cases(evaluation_db):
    """Resumption must skip cases that already have durable outcomes."""
    _, db, user, dataset_id, version_id, case_ids = evaluation_db
    repo = AiRepository(db)
    run = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="running",
        total_cases=len(case_ids),
        execution_owner="crashed",
        lease_expires_at=datetime.now(UTC) - timedelta(seconds=30),
        execution_attempts=1,
    )
    await repo.create_evaluation_run_items_batch(
        [
            {
                "evaluation_run_id": run.id,
                "evaluation_case_id": case_ids[0],
                "ai_run_id": None,
                "score": 0.0,
                "passed": False,
                "notes": "errored earlier",
                "execution_issue": "errored",
            },
            {
                "evaluation_run_id": run.id,
                "evaluation_case_id": case_ids[1],
                "ai_run_id": None,
                "score": 0.0,
                "passed": False,
                "notes": "cancelled earlier",
                "execution_issue": "cancelled",
            },
        ]
    )
    await db.commit()

    remaining = await repo.list_dataset_cases_keyset(
        dataset_id, limit=200, evaluation_run_id=run.id
    )
    assert {case.id for case in remaining} == set(case_ids[2:])
    assert await repo.claim_evaluation_run(run.id, owner="resumed") is True
    await db.commit()
    resumed = await repo.get_evaluation_run_by_id(run.id)
    assert resumed is not None
    assert resumed.execution_attempts == 2
    assert resumed.execution_owner == "resumed"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_failed_case_accounting_and_run_status(evaluation_db):
    """Errored/cancelled outcomes are counted and downgrade the final status."""
    _, db, user, dataset_id, version_id, case_ids = evaluation_db
    repo = AiRepository(db)
    run = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="running",
        total_cases=3,
        execution_owner="owner-1",
        lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
        execution_attempts=1,
    )
    ai_run = AiRun(id=uuid4().hex, user_id=user.id, provider_key="local", model_name="test")
    db.add(ai_run)
    await db.flush()
    await repo.create_evaluation_run_items_batch(
        [
            {
                "evaluation_run_id": run.id,
                "evaluation_case_id": case_ids[0],
                "ai_run_id": ai_run.id,
                "score": 1.0,
                "passed": True,
                "notes": "passed",
            },
            {
                "evaluation_run_id": run.id,
                "evaluation_case_id": case_ids[1],
                "ai_run_id": None,
                "score": 0.0,
                "passed": False,
                "notes": "provider failed",
                "execution_issue": "errored",
            },
            {
                "evaluation_run_id": run.id,
                "evaluation_case_id": case_ids[2],
                "ai_run_id": None,
                "score": 0.0,
                "passed": False,
                "notes": "interrupted",
                "execution_issue": "cancelled",
            },
        ]
    )
    await db.commit()

    refreshed = await repo.get_evaluation_run_by_id(run.id)
    assert refreshed is not None
    assert (
        refreshed.attempted_cases,
        refreshed.passed_cases,
        refreshed.errored_cases,
        refreshed.cancelled_cases,
    ) == (3, 1, 1, 1)
    assert refreshed.successful_cases == 1
    assert refreshed.average_score == round(1.0 / 3, 4) or refreshed.average_score == 1.0 / 3

    service = evaluations.AiEvaluationService(db)
    token = evaluations._execution.set((run.id, "owner-1", refreshed.created_at))
    try:
        await service._end_evaluation_run(run.id, status="completed")
    finally:
        evaluations._execution.reset(token)
    finalized = await repo.get_evaluation_run_by_id(run.id)
    assert finalized is not None
    assert finalized.status == "partially_failed"
    assert finalized.completed_at is not None


@pytest.mark.asyncio
@pytest.mark.integration
async def test_cancellation_during_provider_execution_persists_cancelled_case(
    evaluation_db,
):
    """Cancelling mid-provider must flush a cancelled outcome and cancel the run."""
    _, db, user, dataset_id, version_id, _ = evaluation_db
    repo = AiRepository(db)
    run = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="queued",
        total_cases=len(evaluation_db[-1]),
    )
    await db.commit()
    assert await repo.claim_evaluation_run(run.id, owner="owner-1") is True
    await db.commit()

    service = evaluations.AiEvaluationService(db)
    started = asyncio.Event()

    async def blocked(**_kwargs):
        started.set()
        await asyncio.Future()

    service._execute_evaluation_case = blocked  # type: ignore[method-assign]
    token = evaluations._execution.set((run.id, "owner-1", run.created_at))
    task = asyncio.create_task(
        service._run_evaluation_cases(
            prompt=SimpleNamespace(),
            dataset_id=dataset_id,
            evaluation_run_id=run.id,
        )
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await service._end_evaluation_run(run.id, status="cancelled")
    finally:
        evaluations._execution.reset(token)

    cancelled = await repo.get_evaluation_run_by_id(run.id)
    assert cancelled is not None
    assert cancelled.cancelled_cases >= 1
    assert cancelled.status == "cancelled"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_lease_loss_rejects_result_persistence(evaluation_db):
    """A worker that lost its lease may not persist results."""
    _, db, user, dataset_id, version_id, case_ids = evaluation_db
    repo = AiRepository(db)
    run = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="queued",
    )
    await db.commit()
    assert await repo.claim_evaluation_run(run.id, owner="owner-1") is True
    await db.commit()

    result = evaluations._EvaluationCaseResult(
        case_ids[0], str(uuid4()), 0.0, False, "lost lease", "errored"
    )
    token = evaluations._execution.set((run.id, "different-owner", run.created_at))
    try:
        with pytest.raises(RuntimeError, match="lease lost"):
            await evaluations._commit_results(run.id, [result], {})
    finally:
        evaluations._execution.reset(token)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_queue_saturation_runs_with_bounded_concurrency(evaluation_db, monkeypatch):
    """Real DB execution respects concurrency and bounded persistence batches."""
    _, db, user, dataset_id, version_id, case_ids = evaluation_db
    monkeypatch.setattr(settings, "AI_EVALUATION_CONCURRENCY", 2)
    monkeypatch.setattr(evaluations, "_EVALUATION_PERSIST_BATCH", 2)
    repo = AiRepository(db)
    run = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="queued",
        total_cases=len(case_ids),
    )
    await db.commit()
    assert await repo.claim_evaluation_run(run.id, owner="owner-1") is True
    await db.commit()

    service = evaluations.AiEvaluationService(db)
    active = 0
    peak = 0

    async def fake_execute(*, case, ai_run_id, **_kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.01)
            return evaluations._EvaluationCaseResult(
                case.id, ai_run_id, 0.0, False, "simulated provider failure", "errored"
            )
        finally:
            active -= 1

    service._execute_evaluation_case = fake_execute  # type: ignore[method-assign]
    token = evaluations._execution.set((run.id, "owner-1", run.created_at))
    try:
        await service._run_evaluation_cases(
            prompt=SimpleNamespace(),
            dataset_id=dataset_id,
            evaluation_run_id=run.id,
        )
    finally:
        evaluations._execution.reset(token)

    finished = await repo.get_evaluation_run_by_id(run.id)
    assert finished is not None
    assert finished.attempted_cases == len(case_ids)
    assert finished.errored_cases == len(case_ids)
    assert finished.status == "failed"
    assert peak <= 2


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

    async def unavailable(_event):
        raise RuntimeError("broker unavailable")

    delivered = await OutboxService(db).publish_pending(
        {"ai.evaluation.queued.v1": unavailable}, limit=1000
    )
    assert delivered == 0
    await db.commit()
    failed = await db.scalar(select(OutboxEvent).where(OutboxEvent.id == event.id))
    assert failed is not None
    assert failed.status == "pending"
    assert failed.attempts == 1
    assert failed.last_error == "RuntimeError"
    await db.execute(delete(OutboxEvent).where(OutboxEvent.aggregate_id == run_id))
    await db.commit()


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
async def test_stream_rejects_events_after_terminal_completion():
    """A duplicate terminal event is a protocol error, not a second completion."""

    class DuplicateTerminalProvider:
        key = "local"

        async def stream_contract(self, request):
            response = AiProviderResponse(
                provider_key="local", model=request.model, output_text="answer"
            )
            yield AiRunCompletedEvent(run_id="run-1", sequence=1, response=response)
            yield AiRunCompletedEvent(run_id="run-1", sequence=2, response=response)

    stream = AiStreamingService(heartbeat_seconds=60).stream(
        DuplicateTerminalProvider(),
        SimpleNamespace(model="test", max_output_tokens=10, timeout_seconds=5),
    )
    with pytest.raises(AiProviderError, match="after terminal"):
        async for _event in stream:
            pass


@pytest.mark.asyncio
async def test_stream_cancellation_closes_provider_iterator():
    """Cancelling the consumer must close and cancel the provider stream."""

    class BlockingProvider:
        key = "local"
        closed = asyncio.Event()

        async def stream_contract(self, _request):
            try:
                yield AiTextDeltaEvent(run_id="run-1", sequence=1, delta="a")
                await asyncio.Future()
            finally:
                BlockingProvider.closed.set()

    started = asyncio.Event()

    async def consume():
        stream = AiStreamingService(heartbeat_seconds=60).stream(
            BlockingProvider(),
            SimpleNamespace(model="test", max_output_tokens=10, timeout_seconds=5),
        )
        async for _event in stream:
            started.set()
            await asyncio.Future()

    task = asyncio.create_task(consume())
    await asyncio.wait_for(started.wait(), timeout=3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(BlockingProvider.closed.wait(), timeout=3)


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
    record_property("connection_budget", budget["budget"])
    record_property("connection_headroom", budget["headroom"])
    assert budget["api_per_process"] == settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW
    assert budget["worker_per_process"] == (
        settings.DB_WORKER_POOL_SIZE + settings.DB_WORKER_MAX_OVERFLOW
    )
    assert budget["within_budget"] is True
