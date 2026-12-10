from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from backend.core.config import settings
from backend.modules.ai import evaluations
from backend.modules.ai.contracts import (
    AiProviderResponse,
    AiRunCompletedEvent,
    AiUsage,
)
from backend.modules.ai.providers import LocalHeuristicProvider
from backend.modules.ai.repository import AiRepository
from backend.modules.ai.schemas import AiStreamRequest
from backend.modules.ai.stream_routes import stream_ai_run


def _repo(db) -> AiRepository:
    return AiRepository(db)


@pytest.mark.asyncio
async def test_stream_preserves_provider_completed_output_without_text_deltas() -> None:  # noqa: C901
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

        async def validate_voice_sources(self, _user_id, _history, **_kwargs):
            return None

        async def validate_voice_source(self, _user_id, _recording_id, _transcript_id, **_kwargs):
            return None

        async def persist_message(self, **_kwargs):
            return SimpleNamespace(id="msg-1")

        async def commit(self):
            return None

        async def rollback(self):
            return None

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

    payload = AiStreamRequest(user_prompt="hello", response_format="json")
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
            organization_id=None,
        )
        events = [chunk async for chunk in response.body_iterator]

    body = "".join(events)
    assert "event: run.completed" in body
    assert "full provider answer" in body
    assert completed["output_text"] == "full provider answer"
    assert completed.get("status", "completed") == "completed"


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
async def test_low_volume_evaluation_result_flushes_before_sentinel(monkeypatch) -> None:
    monkeypatch.setattr(evaluations, "_EVALUATION_FLUSH_INTERVAL_SECONDS", 0.02, raising=False)
    result = evaluations._EvaluationCaseResult("case-1", "run-1", 1.0, True, "passed")
    queue = asyncio.Queue()
    pending = {result.case_id: result}
    committed = asyncio.Event()
    batches = []

    async def commit(_run_id, batch, current):
        batches.append([item.case_id for item in batch])
        current.pop(result.case_id)
        committed.set()

    monkeypatch.setattr(evaluations, "_commit_results", commit)
    writer = asyncio.create_task(evaluations._persist_evaluation_results(queue, "run", pending))
    try:
        await queue.put(result)
        await asyncio.wait_for(committed.wait(), 1)
        assert not writer.done()
        await queue.put(None)
        await writer
    finally:
        writer.cancel()
    assert batches == [["case-1"]]
    assert pending == {}


@pytest.mark.asyncio
async def test_empty_queue_does_not_flush_and_cancelled_commit_keeps_pending(monkeypatch) -> None:
    monkeypatch.setattr(evaluations, "_EVALUATION_FLUSH_INTERVAL_SECONDS", 0.02, raising=False)
    queue = asyncio.Queue()
    result = evaluations._EvaluationCaseResult("case-1", "run-1", 1.0, True, "passed")
    pending = {result.case_id: result}
    calls = []

    async def cancelled_commit(_run_id, _batch, _pending):
        calls.append(1)
        raise asyncio.CancelledError

    monkeypatch.setattr(evaluations, "_commit_results", cancelled_commit)
    writer = asyncio.create_task(evaluations._persist_evaluation_results(queue, "run", pending))
    await asyncio.sleep(0.06)
    assert calls == []
    await queue.put(result)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(writer, 0.2)
    assert pending == {"case-1": result}
