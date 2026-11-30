import pytest
from pydantic import BaseModel

from backend.modules.agents.contracts import (
    ApprovalRequirement,
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    TypedToolRegistry,
)
from backend.modules.agents.runtime import AgentDefinitionConfig, AgentRuntime
from backend.modules.agents.workflow import _state_from_json, _state_to_json
from backend.modules.ai.contracts import AiMessage, AiMessageRole, AiProviderResponse, AiToolCall


class Payload(BaseModel):
    value: int


@pytest.mark.asyncio
async def test_native_read_replay_revalidates_resource_authorization():
    permitted = True
    registry = TypedToolRegistry()

    async def read(payload, _context):
        if not permitted:
            raise ToolExecutionDenied("Resource access revoked")
        return payload

    registry.register(
        ToolDefinition(identifier="native.read"),
        input_model=Payload,
        output_model=Payload,
        handler=read,
    )
    runtime = AgentRuntime(provider=None, tools=registry)
    definition = AgentDefinitionConfig(
        key="test", name="Test", model_name="test", tool_ids=["native.read"]
    )
    context = ToolExecutionContext(user_id="user", tenant_id="user", run_id="run")
    call = {"name": "native.read", "arguments": {"value": 1}}
    await runtime._execute_tool(call, definition=definition, context=context)
    permitted = False
    with pytest.raises(ToolExecutionDenied):
        await runtime._execute_tool(call, definition=definition, context=context)


@pytest.mark.asyncio
async def test_approval_preserves_remaining_model_calls_across_checkpoint():
    calls = []
    registry = TypedToolRegistry()

    async def execute(payload, _context):
        calls.append(payload.value)
        return payload

    for index in (1, 2, 3):
        registry.register(
            ToolDefinition(
                identifier=f"queue.tool{index}",
                approval_requirement=ApprovalRequirement.ALWAYS
                if index == 2
                else ApprovalRequirement.NEVER,
            ),
            input_model=Payload,
            output_model=Payload,
            handler=execute,
        )

    class Model:
        turns = 0

        async def generate_contract(self, request):
            self.turns += 1
            if self.turns == 1:
                return AiProviderResponse(
                    provider_key="test",
                    model="test",
                    tool_calls=[
                        AiToolCall(
                            id=f"call-{index}",
                            name=f"queue.tool{index}",
                            arguments={"value": index},
                        )
                        for index in (1, 2, 3)
                    ],
                )
            assert [
                message.tool_call_id
                for message in request.messages
                if message.role == AiMessageRole.TOOL
            ] == ["call-1", "call-2", "call-3"]
            return AiProviderResponse(provider_key="test", model="test", output_text="complete")

    runtime = AgentRuntime(provider=Model(), tools=registry)
    definition = AgentDefinitionConfig(
        key="queue",
        name="Queue",
        model_name="test",
        tool_ids=[f"queue.tool{index}" for index in (1, 2, 3)],
    )
    state, _ = await runtime.run(
        definition,
        run_id="run",
        user_id="user",
        tenant_id="user",
        messages=[AiMessage(role=AiMessageRole.USER, content="Run")],
    )
    assert state.status == "awaiting_approval"
    assert calls == [1]
    restored = _state_from_json(_state_to_json(state))
    assert len(restored.pending_tool_calls) == 2
    assert restored.approval is not None
    state, _ = await runtime.run(
        definition,
        run_id="run",
        user_id="user",
        tenant_id="user",
        messages=[],
        initial_state=restored,
        approved_action_hashes=frozenset({restored.approval.parameters_hash}),
    )
    assert state.status == "completed"
    assert calls == [1, 2, 3]


def test_registry_exposes_only_the_latest_schema_per_tool():
    registry = TypedToolRegistry()

    async def echo(payload, _context):
        return payload

    for version in (1, 2):
        registry.register(
            ToolDefinition(identifier="versioned.tool", version=version),
            input_model=Payload,
            output_model=Payload,
            handler=echo,
        )
    schemas = registry.schemas()
    assert len(schemas) == 1
    assert schemas[0]["version"] == 2
