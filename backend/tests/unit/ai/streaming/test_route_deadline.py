"""Interactive streaming deadlines produce the normal terminal failure frame."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.ai import stream_routes


@pytest.mark.asyncio
async def test_direct_stream_deadline_finishes_run(monkeypatch):
    monkeypatch.setattr(stream_routes.settings, "AI_REQUEST_TIMEOUT_SECONDS", 0.01)

    async def stalled(_request):
        await asyncio.sleep(1)
        yield "unreachable"

    service = SimpleNamespace(complete_run=AsyncMock())
    run = SimpleNamespace(
        provider_key="test", input_tokens=0, output_tokens=0, provider_request_id=None, id="run"
    )
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    gateway = SimpleNamespace(stream=stalled)
    frames = [
        frame
        async for frame in stream_routes._generate_stream_inner(
            service, run, request, gateway, object(), "conversation"
        )
    ]

    assert any("run.failed" in frame for frame in frames)
    assert service.complete_run.call_args.kwargs["status"] == "failed"


@pytest.mark.asyncio
async def test_orchestrated_deadline_reports_timeout(monkeypatch):
    monkeypatch.setattr(
        stream_routes.settings, "AI_INTERACTIVE_ORCHESTRATION_TIMEOUT_SECONDS", 0.01
    )

    async def stalled(**_kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr(
        stream_routes, "AssistantOrchestrator", lambda **_kwargs: SimpleNamespace(execute=stalled)
    )
    monkeypatch.setattr(
        stream_routes,
        "AssistantCheckpointWriter",
        lambda **_kwargs: SimpleNamespace(workflow_id="workflow"),
    )
    monkeypatch.setattr(stream_routes, "PostgresExecutionLedger", lambda **_kwargs: object())
    service = SimpleNamespace(complete_run=AsyncMock())
    run = SimpleNamespace(
        provider_key="test", input_tokens=0, output_tokens=0, provider_request_id=None, id="run"
    )
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    frames = [
        frame
        async for frame in stream_routes._generate_agent_stream(
            service,
            run,
            request,
            object(),
            conversation_id="conversation",
            sources=[],
            sources_event=None,
            system_prompt="",
            messages=[],
            model="test",
            provider_key="test",
            user=SimpleNamespace(id="user"),
            policy=None,
            scope=None,
        )
    ]
    assert any('"error_type":"timeout"' in frame for frame in frames)
    assert service.complete_run.call_args.kwargs["error_message"] == "Assistant execution timed out"
