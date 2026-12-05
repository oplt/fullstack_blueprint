"""Runtime propagates the authoritative organization scope to tool execution."""

from __future__ import annotations

import json

import pytest
from backend.modules.agents.contracts import (
    ApprovalRequirement,
    ToolDefinition,
    ToolExecutionResult,
    ToolSideEffect,
    TypedToolRegistry,
)
from backend.modules.agents.execution_ledger import InMemoryToolExecutionLedger
from backend.modules.agents.runtime import (
    AgentDefinitionConfig,
    AgentRuntime,
    _serialize_tool_output,
)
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

    async def record(self, _result, context) -> None:
        self.organization_ids.append(context.organization_id)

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
    runtime = AgentRuntime(
        provider=ToolThenAnswer(), tools=registry, ledger=ledger, audit_sink=ledger
    )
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


class _ReadLedger(InMemoryToolExecutionLedger):
    def __init__(self) -> None:
        super().__init__()
        self.execute_calls = 0
        self.recorded = 0

    async def execute(self, **_kwargs):
        self.execute_calls += 1
        raise AssertionError("Read tools must not use the durable write ledger")

    async def record(self, _result, _context) -> None:
        self.recorded += 1


class _WriteLedger(InMemoryToolExecutionLedger):
    def __init__(self) -> None:
        super().__init__()
        self.execute_calls = 0

    async def execute(self, **kwargs):
        self.execute_calls += 1
        return await super().execute(**kwargs)


class _OneToolThenAnswer:
    def __init__(self, name: str, arguments: dict) -> None:
        self.name = name
        self.arguments = arguments
        self.calls = 0

    async def generate_contract(self, request):
        self.calls += 1
        if self.calls == 1:
            return AiProviderResponse(
                provider_key="test",
                model=request.model,
                output_text="",
                tool_calls=[AiToolCall(name=self.name, arguments=self.arguments)],
            )
        return AiProviderResponse(provider_key="test", model=request.model, output_text="done")


@pytest.mark.asyncio
async def test_read_tools_revalidate_without_the_write_ledger():
    registry = TypedToolRegistry()
    registry.register(
        ToolDefinition(identifier="test.read", side_effect=ToolSideEffect.READ_ONLY),
        input_model=EchoInput,
        output_model=EchoOutput,
        handler=echo,
    )
    ledger = _ReadLedger()
    runtime = AgentRuntime(
        provider=_OneToolThenAnswer("test.read", {"value": "fresh"}),
        tools=registry,
        ledger=ledger,
        audit_sink=ledger,
    )
    state, _response = await runtime.run(
        AgentDefinitionConfig(key="test", name="Test", model_name="test", tool_ids=["test.read"]),
        run_id="run-read",
        user_id="user-1",
        tenant_id="user-1",
        organization_id="org-1",
        project_id="project-1",
        document_ids=("document-1",),
        permissions=frozenset({"ai.tool.read"}),
        messages=[],
    )
    assert state.status == "completed"
    assert ledger.execute_calls == 0
    assert ledger.recorded == 1


@pytest.mark.asyncio
async def test_mutating_tools_still_use_the_durable_ledger():
    async def write(payload: EchoInput, _context):
        return EchoOutput(value=payload.value)

    registry = TypedToolRegistry()
    registry.register(
        ToolDefinition(
            identifier="test.write",
            side_effect=ToolSideEffect.DATA_MODIFYING,
            approval_requirement=ApprovalRequirement.NEVER,
        ),
        input_model=EchoInput,
        output_model=EchoOutput,
        handler=write,
    )
    ledger = _WriteLedger()
    runtime = AgentRuntime(
        provider=_OneToolThenAnswer("test.write", {"value": "committed"}),
        tools=registry,
        ledger=ledger,
    )
    state, _response = await runtime.run(
        AgentDefinitionConfig(key="test", name="Test", model_name="test", tool_ids=["test.write"]),
        run_id="run-write",
        user_id="user-1",
        tenant_id="user-1",
        permissions=frozenset({"ai.tool.read"}),
        messages=[],
    )
    assert state.status == "completed"
    assert ledger.execute_calls == 1


def test_tool_output_truncation_keeps_valid_json_and_control_fields():
    serialized = _serialize_tool_output(
        {
            "total": 900,
            "returned": 1,
            "has_more": True,
            "items": [{"text": "İstanbul " * 20_000}],
        }
    )
    parsed = json.loads(serialized)
    assert parsed["truncated"] is True
    assert parsed["total"] == 900
    assert parsed["has_more"] is True
    assert len(serialized.encode("utf-8")) <= 32_000


class _NeverCalledProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def generate_contract(self, _request):
        self.calls += 1
        raise AssertionError("Provider must not be called when the pre-call budget fails")


@pytest.mark.asyncio
async def test_pre_call_budget_rejects_before_provider_call():
    provider = _NeverCalledProvider()
    registry = TypedToolRegistry()
    registry.register(
        ToolDefinition(identifier="test.echo"),
        input_model=EchoInput,
        output_model=EchoOutput,
        handler=echo,
    )
    runtime = AgentRuntime(provider=provider, tools=registry)
    state, _response = await runtime.run(
        AgentDefinitionConfig(
            key="test",
            name="Test",
            model_name="test",
            tool_ids=["test.echo"],
            max_tokens=12,
            max_output_tokens=10_000,
            context_window=100,
        ),
        run_id="run-budget",
        user_id="user-1",
        tenant_id="user-1",
        messages=[AiMessage(role=AiMessageRole.USER, content="a long prompt " * 200)],
    )
    assert state.status == "failed"
    assert "budget" in (state.last_error or "").lower()
    assert provider.calls == 0


@pytest.mark.asyncio
async def test_transient_read_failure_is_reported_as_degraded_evidence():
    async def unavailable(_payload, _context):
        raise TimeoutError("storage timeout")

    registry = TypedToolRegistry()
    registry.register(
        ToolDefinition(identifier="test.read"),
        input_model=EchoInput,
        output_model=EchoOutput,
        handler=unavailable,
    )
    runtime = AgentRuntime(
        provider=_OneToolThenAnswer("test.read", {"value": "x"}),
        tools=registry,
    )
    state, _response = await runtime.run(
        AgentDefinitionConfig(key="test", name="Test", model_name="test", tool_ids=["test.read"]),
        run_id="run-degraded",
        user_id="user-1",
        tenant_id="user-1",
        messages=[],
    )
    tool_messages = [m for m in state.messages if m["role"] == "tool"]
    assert state.status == "completed"
    assert "read_unavailable" in tool_messages[0]["content"]
