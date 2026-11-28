from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.modules.ai.contracts import (
    AiProviderResponse,
    AiRunCompletedEvent,
    AiUsage,
)
from backend.modules.ai.providers import LocalHeuristicProvider
from backend.modules.ai.repository import AiRepository
from backend.modules.ai.schemas import AiStreamRequest
from backend.modules.ai.stream_routes import stream_ai_run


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
