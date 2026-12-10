from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from backend.core.config import settings
from backend.modules.ai import evaluations
from backend.modules.ai.repository import AiRepository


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
        await service._end_evaluation_run(run.id, status="completed")
    finally:
        evaluations._execution.reset(token)

    finished = await repo.get_evaluation_run_by_id(run.id)
    assert finished is not None
    assert finished.attempted_cases == len(case_ids)
    assert finished.errored_cases == len(case_ids)
    assert finished.status == "failed"
    assert peak <= 2
