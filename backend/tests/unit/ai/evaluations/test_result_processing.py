from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.ai import evaluations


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
    await service._end_evaluation_run("run", status="completed")

    assert run.status == "completed"
    assert peak_pending <= (2 * batch_size) + concurrency
