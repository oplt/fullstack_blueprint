"""Runtime propagates the authoritative organization scope to tool execution."""

from __future__ import annotations

import pytest
from backend.modules.agents.contracts import (
    ToolDefinition,
    ToolExecutionResult,
    ToolSideEffect,
    TypedToolRegistry,
)
from backend.modules.agents.execution_ledger import InMemoryToolExecutionLedger
from backend.modules.agents.runtime import AgentDefinitionConfig, AgentRuntime
from backend.modules.ai.contracts import (
    AiMessage,
    AiMessageRole,
    AiProviderResponse,
    AiToolCall,
)
from pydantic import BaseModel


class EchoInput(BaseModel):
    value: str


class EchoOutput(BaseModel):
    value: str


async def echo(payload: EchoInput, context):
    assert context.organization_id == "org-1"
    assert context.tenant_id == "user-1"
    assert context.project_id == "project-1"
    assert context.document_ids == ("document-1",)
    return EchoOutput(value=payload.value)


class RecordingLedger(InMemoryToolExecutionLedger):
    def __init__(self) -> None:
        super().__init__()
        self.organization_ids: list[str | None] = []

    async def execute(self, *, definition, context, **kwargs) -> ToolExecutionResult:
        self.organization_ids.append(context.organization_id)
        return await super().execute(definition=definition, context=context, **kwargs)


class ToolThenAnswer:
    def __init__(self) -> None:
        self.calls = 0

    async def generate_contract(self, request):
        self.calls += 1
        if self.calls == 1:
            return AiProviderResponse(
                provider_key="test",
                model=request.model,
                output_text="",
                tool_calls=[AiToolCall(name="test.echo", arguments={"value": "hi"})],
            )
        return AiProviderResponse(
            provider_key="test",
            model=request.model,
            output_text="done",
        )


@pytest.mark.asyncio
async def test_runtime_passes_organization_and_policy_to_tools():
    registry = TypedToolRegistry()
    registry.register(
        ToolDefinition(identifier="test.echo", side_effect=ToolSideEffect.READ_ONLY),
        input_model=EchoInput,
        output_model=EchoOutput,
        handler=echo,
    )
    ledger = RecordingLedger()
    runtime = AgentRuntime(provider=ToolThenAnswer(), tools=registry, ledger=ledger)
    state, _response = await runtime.run(
        AgentDefinitionConfig(
            key="test",
            name="Test",
            model_name="test",
            tool_ids=["test.echo"],
        ),
        run_id="run-1",
        user_id="user-1",
        tenant_id="user-1",
        organization_id="org-1",
        project_id="project-1",
        document_ids=("document-1",),
        processing_policy="cloud_allowed",
        messages=[AiMessage(role=AiMessageRole.USER, content="hi")],
    )

    assert state.status == "completed"
    assert state.organization_id == "org-1"
    assert state.processing_policy == "cloud_allowed"
    assert ledger.organization_ids == ["org-1"]
