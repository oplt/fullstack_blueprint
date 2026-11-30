from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from backend.modules.ai import evaluations
from backend.modules.ai.models import (
    AiEvaluationRunItem,
    AiRun,
)
from backend.modules.ai.repository import AiRepository
from sqlalchemy import func, select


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
