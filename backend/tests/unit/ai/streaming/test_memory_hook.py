"""Unified assistant finalization queues memory at most once from the durable turn."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from backend.modules.ai import streaming
from backend.modules.ai.streaming import AiStreamService


def _run(**overrides):
    values = {
        "id": "run-1",
        "status": "running",
        "user_id": "owner",
        "agent_id": "assistant",
        "variables_json": {"project_id": "project-1"},
        "tenant_id": "owner",
        "provider_key": "test",
        "model_name": "test",
        "estimated_cost_micros": 0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _database(*scalars):
    db = SimpleNamespace(
        scalar=AsyncMock(side_effect=scalars),
        execute=AsyncMock(),
        commit=AsyncMock(),
        add=MagicMock(),
    )

    class _Session:
        async def __aenter__(self):
            return db

        async def __aexit__(self, *_exc):
            return False

    return db, _Session()


@pytest.mark.asyncio
async def test_completed_assistant_turn_queues_once_from_persisted_user_message(
    monkeypatch,
) -> None:
    run = _run()
    message = SimpleNamespace(id="message-1", content_json="I prefer concise replies.")
    _db, session = _database(run, message)
    queue = AsyncMock()
    monkeypatch.setattr("backend.core.db.session.SessionLocal", lambda: session)
    monkeypatch.setattr(
        streaming,
        "AiRepository",
        lambda _db: SimpleNamespace(create_usage_record=AsyncMock()),
    )
    monkeypatch.setattr(AiStreamService, "_queue_assistant_memory_extraction", queue)
    service = object.__new__(AiStreamService)

    await service.complete_run(
        run,
        output_text="Understood.",
        input_tokens=1,
        output_tokens=1,
        provider_request_id="provider-request",
        conversation_id="conversation-1",
        persist_assistant=False,
    )

    queue.assert_awaited_once_with(
        user_id="owner",
        agent_id="assistant",
        run_id="run-1",
        project_id="project-1",
        source_message_id="message-1",
        source_content="I prefer concise replies.",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["failed", "cancelled"])
async def test_failed_or_cancelled_assistant_turn_never_queues(monkeypatch, status) -> None:
    run = _run()
    _db, session = _database(run)
    queue = AsyncMock()
    monkeypatch.setattr("backend.core.db.session.SessionLocal", lambda: session)
    monkeypatch.setattr(
        streaming,
        "AiRepository",
        lambda _db: SimpleNamespace(create_usage_record=AsyncMock()),
    )
    monkeypatch.setattr(AiStreamService, "_queue_assistant_memory_extraction", queue)
    service = object.__new__(AiStreamService)

    await service.complete_run(
        run,
        output_text="",
        input_tokens=1,
        output_tokens=0,
        provider_request_id=None,
        status=status,
        conversation_id="conversation-1",
        persist_assistant=False,
    )

    queue.assert_not_awaited()


@pytest.mark.asyncio
async def test_messaging_origin_does_not_double_queue_via_assistant(monkeypatch) -> None:
    run = _run(origin="messaging")
    message = SimpleNamespace(id="message-1", content_json="I prefer concise replies.")
    _db, session = _database(run, message)
    queue = AsyncMock()
    monkeypatch.setattr("backend.core.db.session.SessionLocal", lambda: session)
    monkeypatch.setattr(
        streaming,
        "AiRepository",
        lambda _db: SimpleNamespace(create_usage_record=AsyncMock()),
    )
    monkeypatch.setattr(AiStreamService, "_queue_assistant_memory_extraction", queue)
    service = object.__new__(AiStreamService)

    await service.complete_run(
        run,
        output_text="Understood.",
        input_tokens=1,
        output_tokens=1,
        provider_request_id=None,
        conversation_id="conversation-1",
        persist_assistant=False,
    )

    queue.assert_not_awaited()


@pytest.mark.asyncio
async def test_completed_assistant_turn_without_durable_user_message_never_queues(
    monkeypatch,
) -> None:
    run = _run()
    _db, session = _database(run, None)
    queue = AsyncMock()
    monkeypatch.setattr("backend.core.db.session.SessionLocal", lambda: session)
    monkeypatch.setattr(
        streaming,
        "AiRepository",
        lambda _db: SimpleNamespace(create_usage_record=AsyncMock()),
    )
    monkeypatch.setattr(AiStreamService, "_queue_assistant_memory_extraction", queue)
    service = object.__new__(AiStreamService)

    await service.complete_run(
        run,
        output_text="Understood.",
        input_tokens=1,
        output_tokens=1,
        provider_request_id=None,
        conversation_id="conversation-1",
        persist_assistant=False,
    )

    queue.assert_not_awaited()
