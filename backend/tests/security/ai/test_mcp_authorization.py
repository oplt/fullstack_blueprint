"""Explicit external turns retain confidentiality and bypass native retrieval."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.processing_policy import ProcessingPolicy, current_policy, strictest, use_policy
from backend.modules.ai import stream_routes
from backend.modules.ai.schemas import AiStreamRequest
from backend.modules.mcp import registry
from backend.modules.mcp.service import McpService
from fastapi import HTTPException


@pytest.fixture
def route(monkeypatch):
    service = SimpleNamespace(
        ensure_conversation=AsyncMock(return_value=SimpleNamespace(id="conversation")),
        validate_voice_sources=AsyncMock(),
        validate_voice_source=AsyncMock(),
        create_run=AsyncMock(return_value=SimpleNamespace(id="run", model_name="test")),
        persist_message=AsyncMock(),
        get_turn=AsyncMock(return_value=None),
        admit_turn=AsyncMock(return_value=(None, True, False)),
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )
    monkeypatch.setattr(stream_routes, "AiStreamService", lambda _db: service)
    monkeypatch.setattr(
        stream_routes.AiModelGateway,
        "select",
        lambda *_args, **_kwargs: (SimpleNamespace(key="local"), None, "test"),
    )
    monkeypatch.setattr(registry, "enabled", lambda: True)
    monkeypatch.setattr(stream_routes, "_model_supports_tools", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(McpService, "preflight", AsyncMock())
    monkeypatch.setattr(
        stream_routes,
        "_resolve_assistant_context",
        AsyncMock(
            return_value=SimpleNamespace(
                system_context=None,
                retrieval_degraded=False,
                no_matches=False,
                memory_degraded=False,
                chunks=[],
            )
        ),
    )
    monkeypatch.setattr(
        stream_routes,
        "_validate_page_context",
        AsyncMock(side_effect=lambda _db, _user, page, **_kwargs: page),
    )

    async def policy(_db, _user, *, recording_id, transcript_id, **_kwargs):
        return strictest(
            current_policy(), ProcessingPolicy.LOCAL_ONLY if recording_id or transcript_id else None
        )

    monkeypatch.setattr(stream_routes, "context_policy", policy)

    async def call(**kwargs):
        return await stream_routes.stream_ai_run(
            AiStreamRequest(**kwargs),
            SimpleNamespace(),
            db=SimpleNamespace(rollback=AsyncMock(), commit=AsyncMock()),
            current_user=SimpleNamespace(id="user"),
            _rate_limit=None,
            organization_id=None,
        )

    return call


@pytest.mark.asyncio
async def test_mcp_connection_scope_uses_the_unified_capability_pipeline(route, monkeypatch):
    seen = {}

    async def generate(*_args, **kwargs):
        seen.update(kwargs)
        yield "done"

    monkeypatch.setattr(stream_routes, "_generate_agent_stream", generate)
    response = await route(
        user_prompt="find issues",
        retrieval_mode="auto",
        mcp_connection_id="selected",
    )
    assert [chunk async for chunk in response.body_iterator] == ["done"]
    assert seen["mcp_connection_id"] == "selected"
    assert stream_routes._resolve_assistant_context.await_count == 0


@pytest.mark.asyncio
async def test_external_connection_rejects_internal_retrieval(route):
    with pytest.raises(HTTPException) as error:
        await route(
            user_prompt="find issues", retrieval_mode="required", mcp_connection_id="selected"
        )
    assert error.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [404, 409, 503])
async def test_selected_connection_failure_stops_before_stream(route, monkeypatch, status):
    preflight = AsyncMock(side_effect=HTTPException(status, "Connection unavailable"))
    monkeypatch.setattr(McpService, "preflight", preflight)
    with pytest.raises(HTTPException) as error:
        await route(user_prompt="find issues", mcp_connection_id="selected")
    assert error.value.status_code == status
    preflight.assert_awaited_once_with("user", "selected")


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["page", "voice"])
async def test_private_context_blocks_mcp_before_streaming(route, source):
    context = (
        {"page_context": {"module": "other", "recording_id": "private"}}
        if source == "page"
        else {"voice_source": {"recording_id": "private", "transcript_id": "transcript"}}
    )
    with pytest.raises(HTTPException) as error:
        await route(user_prompt="find issues", mcp_connection_id="selected", **context)
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_local_only_organization_cannot_use_mcp(route):
    with use_policy(ProcessingPolicy.LOCAL_ONLY), pytest.raises(HTTPException) as error:
        await route(user_prompt="find issues", mcp_connection_id="selected")
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_disabled_mcp_never_falls_back_to_native(route, monkeypatch):
    monkeypatch.setattr(registry, "enabled", lambda: False)
    with pytest.raises(HTTPException) as error:
        await route(user_prompt="find issues", mcp_connection_id="selected")
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_mcp_prompt_prefix_is_not_a_mode(route, monkeypatch):
    seen = {}

    async def generate(*_args, **kwargs):
        seen.update(kwargs)
        yield "done"

    monkeypatch.setattr(stream_routes, "_generate_agent_stream", generate)
    response = await route(user_prompt="mcp:github find issues")
    assert [chunk async for chunk in response.body_iterator] == ["done"]
    assert seen["mcp_connection_id"] is None
