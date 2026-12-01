"""Native/MCP sequences share runtime authorization and budgets; no remote calls."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.processing_policy import ProcessingPolicy, use_policy
from backend.modules.agents.contracts import ToolDefinition, ToolOrigin, TypedToolRegistry
from backend.modules.agents.runtime import AgentDefinitionConfig, AgentRuntime
from backend.modules.ai.contracts import AiProviderResponse, AiToolCall
from pydantic import BaseModel


class Value(BaseModel):
    value: str


@pytest.mark.asyncio
@pytest.mark.parametrize("max_calls, expected", [(2, "completed"), (1, "failed")])
async def test_mixed_sequence_shares_one_call_budget(max_calls, expected):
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
    assert state.status == expected
    assert executed == (["native", "external"] if max_calls == 2 else ["native"])
    if max_calls == 2:
        messages = provider.generate_contract.await_args.args[0].messages
        assert [message.content for message in messages if message.role == "tool"] == [
            '{"value": "native"}',
            '{"value": "external"}',
        ]
