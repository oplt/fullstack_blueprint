"""Phase 1 runtime contracts; scripted providers do not measure model accuracy."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.processing_policy import ProcessingPolicy
from backend.modules.agents.tools import build_diagnostic_tool_registry
from backend.modules.ai.assistant import AssistantOrchestrator, AssistantToolset
from backend.modules.ai.assistant_prompt import build_assistant_system_prompt
from backend.modules.ai.contracts import (
    AiMessage,
    AiMessageRole,
    AiProviderResponse,
    AiToolCall,
)
from backend.modules.ai.routing import ModelRegistry


def response(text="", calls=()):
    return AiProviderResponse(
        provider_key="test",
        model="test-model",
        output_text=text,
        tool_calls=[AiToolCall(name=name, arguments=args) for name, args in calls],
    )


async def execute(responses, *, models=None):
    registry = build_diagnostic_tool_registry()
    gateway = SimpleNamespace(
        models=models or SimpleNamespace(route=lambda *_args, **_kwargs: object()),
        generate_contract=AsyncMock(side_effect=responses),
    )
    orchestrator = AssistantOrchestrator(
        gateway=gateway,
        user=SimpleNamespace(id="user-1", is_admin=False),
        policy=ProcessingPolicy.LOCAL_ONLY,
        toolset=AssistantToolset(registry=registry, tool_ids=["core.echo", "core.join"]),
    )
    state, _ = await orchestrator.execute(
        system_prompt=build_assistant_system_prompt(),
        messages=[AiMessage(role=AiMessageRole.USER, content="Explain and combine the results")],
        model="test-model",
        provider_key="test",
        run_id="run-consolidation",
    )
    return state, gateway


@pytest.mark.asyncio
async def test_direct_answer_needs_one_generation_and_no_tool_execution():
    state, gateway = await execute([response("A direct answer")])
    assert state.output_text == "A direct answer"
    assert state.status == "completed"
    assert state.tool_calls == 0
    assert gateway.generate_contract.await_count == 1


@pytest.mark.asyncio
async def test_mixed_request_returns_each_verified_tool_result_to_model():
    state, gateway = await execute(
        [
            response(calls=[("core.echo", {"value": "evidence"})]),
            response(calls=[("core.join", {"values": ["evidence", "context"]})]),
            response("Combined answer"),
        ]
    )
    assert state.status == "completed"
    assert state.tool_calls == 2
    assert state.output_text == "Combined answer"
    final_request = gateway.generate_contract.await_args.args[0]
    results = [
        message.content for message in final_request.messages if message.role == AiMessageRole.TOOL
    ]
    assert len(results) == 2
    assert '"evidence"' in results[0]
    assert '"evidence context"' in results[1]


@pytest.mark.asyncio
async def test_model_without_tool_support_receives_limitation_and_no_tools():
    # The real catalog rejects this unregistered provider/model for tool use.
    state, gateway = await execute([response("Tools unavailable")], models=ModelRegistry())
    request = gateway.generate_contract.await_args.args[0]
    assert request.tools == []
    assert "cannot execute tools" in request.system_prompt
    assert state.tool_calls == 0
    assert state.output_text == "Tools unavailable"
