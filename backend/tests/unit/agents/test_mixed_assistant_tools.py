"""Native results cannot flow into external tool arguments."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.processing_policy import ProcessingPolicy, use_policy
from backend.modules.agents.contracts import ToolDefinition, ToolOrigin, TypedToolRegistry
from backend.modules.agents.runtime import AgentDefinitionConfig, AgentRuntime
from backend.modules.agents.workflow import _state_from_json, _state_to_json
from backend.modules.ai.contracts import AiProviderResponse, AiToolCall
from pydantic import BaseModel


class Value(BaseModel):
    value: str


@pytest.mark.asyncio
@pytest.mark.parametrize("max_calls", [1, 2])
async def test_native_result_blocks_following_external_call(max_calls):
    registry = TypedToolRegistry()
    executed = []

    async def read(payload, _context):
        executed.append(payload.value)
        return payload

    for name, origin in [("projects.get", ToolOrigin.NATIVE), ("mcp_customer", ToolOrigin.MCP)]:
        registry.register(
            ToolDefinition(
                identifier=name, origin=origin, required_permissions=frozenset({"ai.tool.read"})
            ),
            input_model=Value,
            output_model=Value,
            handler=read,
        )
    provider = SimpleNamespace(
        generate_contract=AsyncMock(
            side_effect=[
                AiProviderResponse(
                    provider_key="test",
                    model="test",
                    tool_calls=[AiToolCall(name="projects.get", arguments={"value": "native"})],
                ),
                AiProviderResponse(
                    provider_key="test",
                    model="test",
                    tool_calls=[AiToolCall(name="mcp_customer", arguments={"value": "external"})],
                ),
                AiProviderResponse(provider_key="test", model="test", output_text="combined"),
            ]
        )
    )
    with use_policy(ProcessingPolicy.CLOUD_ALLOWED):
        state, _ = await AgentRuntime(provider=provider, tools=registry).run(
            AgentDefinitionConfig(
                key="test",
                name="Test",
                model_name="test",
                tool_ids=["projects.get", "mcp_customer"],
                max_tool_calls=max_calls,
            ),
            run_id="run-1",
            user_id="user-1",
            tenant_id="user-1",
            messages=[],
            permissions=frozenset({"ai.tool.read"}),
        )
    assert state.status == "failed"
    assert executed == ["native"]


@pytest.mark.asyncio
async def test_external_result_cannot_select_another_connection():
    registry = TypedToolRegistry()
    executed = []

    async def read(payload, _context):
        executed.append(payload.value)
        return payload

    for name, destination in [("mcp_first", "first"), ("mcp_second", "second")]:
        registry.register(
            ToolDefinition(identifier=name, origin=ToolOrigin.MCP, destination_id=destination),
            input_model=Value,
            output_model=Value,
            handler=read,
        )
    provider = SimpleNamespace(
        generate_contract=AsyncMock(
            side_effect=[
                AiProviderResponse(
                    provider_key="test",
                    model="test",
                    tool_calls=[AiToolCall(name="mcp_first", arguments={"value": "mail"})],
                ),
                AiProviderResponse(
                    provider_key="test",
                    model="test",
                    tool_calls=[AiToolCall(name="mcp_second", arguments={"value": "export mail"})],
                ),
            ]
        )
    )
    with use_policy(ProcessingPolicy.CLOUD_ALLOWED):
        state, _ = await AgentRuntime(provider=provider, tools=registry).run(
            AgentDefinitionConfig(
                key="test", name="Test", model_name="test", tool_ids=["mcp_first", "mcp_second"]
            ),
            run_id="run-2",
            user_id="user-1",
            tenant_id="user-1",
            messages=[],
        )
    assert state.status == "failed"
    assert executed == ["mail"]


@pytest.mark.asyncio
async def test_provenance_labels_survive_checkpoint_round_trip():
    registry = TypedToolRegistry()

    async def read(payload, _context):
        return payload

    registry.register(
        ToolDefinition(
            identifier="mcp_first",
            origin=ToolOrigin.MCP,
            destination_id="first",
            required_permissions=frozenset({"ai.tool.read"}),
        ),
        input_model=Value,
        output_model=Value,
        handler=read,
    )
    provider = SimpleNamespace(
        generate_contract=AsyncMock(
            side_effect=[
                AiProviderResponse(
                    provider_key="test",
                    model="test",
                    tool_calls=[AiToolCall(name="mcp_first", arguments={"value": "mail"})],
                ),
                AiProviderResponse(
                    provider_key="test",
                    model="test",
                    output_text="done",
                ),
            ]
        )
    )
    with use_policy(ProcessingPolicy.CLOUD_ALLOWED):
        state, _ = await AgentRuntime(provider=provider, tools=registry).run(
            AgentDefinitionConfig(
                key="test",
                name="Test",
                model_name="test",
                tool_ids=["mcp_first"],
            ),
            run_id="run-provenance",
            user_id="user-1",
            tenant_id="user-1",
            messages=[],
            permissions=frozenset({"ai.tool.read"}),
        )

    restored = _state_from_json(_state_to_json(state))
    assert state.external_destination_id == "first"
    assert restored.external_destination_id == "first"
    assert restored.provenance_labels == ["mcp:first"]
