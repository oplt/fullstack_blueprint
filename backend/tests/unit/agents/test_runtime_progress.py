"""Runtime progress events remain sanitized and citation-only."""

from __future__ import annotations

import pytest
from backend.modules.agents.contracts import (
    ToolDefinition,
    ToolSideEffect,
    TypedToolRegistry,
)
from backend.modules.agents.runtime import AgentDefinitionConfig, AgentRuntime
from backend.modules.agents.workflow import _state_from_json, _state_to_json
from backend.modules.ai.contracts import (
    AiMessage,
    AiMessageRole,
    AiProviderResponse,
    AiToolCall,
)
from pydantic import BaseModel, Field


class SearchInput(BaseModel):
    query: str


class SearchOutput(BaseModel):
    sources: list[dict] = Field(default_factory=list)


async def search(_payload: SearchInput, _context):
    return SearchOutput(
        sources=[
            {
                "id": "chunk-1",
                "title": "requirements.pdf",
                "snippet": "bounded evidence",
                "sourceType": "document",
                "secret": "not allowed",
            }
        ]
    )


class ToolThenAnswer:
    def __init__(self, arguments: dict | None = None) -> None:
        self.calls = 0
        self.arguments = arguments or {"query": "requirements"}

    async def generate_contract(self, request):
        self.calls += 1
        if self.calls == 1:
            return AiProviderResponse(
                provider_key="test",
                model=request.model,
                output_text="",
                tool_calls=[AiToolCall(name="rag.search", arguments=self.arguments)],
            )
        return AiProviderResponse(
            provider_key="test",
            model=request.model,
            output_text="answer",
        )


@pytest.mark.asyncio
async def test_runtime_emits_sanitized_tool_and_citation_progress():
    registry = TypedToolRegistry()
    registry.register(
        ToolDefinition(identifier="rag.search", side_effect=ToolSideEffect.READ_ONLY),
        input_model=SearchInput,
        output_model=SearchOutput,
        handler=search,
    )
    events = []

    async def sink(event):
        events.append(event)

    state, _response = await AgentRuntime(provider=ToolThenAnswer(), tools=registry).run(
        AgentDefinitionConfig(
            key="test",
            name="Test",
            model_name="test",
            tool_ids=["rag.search"],
        ),
        run_id="run-1",
        user_id="user-1",
        tenant_id="user-1",
        messages=[AiMessage(role=AiMessageRole.USER, content="find requirements")],
        progress_sink=sink,
    )

    assert state.status == "completed"
    assert [event.type for event in events] == [
        "tool.started",
        "tool.completed",
        "sources.updated",
    ]
    assert events[2].sources == [
        {
            "id": "chunk-1",
            "title": "requirements.pdf",
            "snippet": "bounded evidence",
            "sourceType": "document",
        }
    ]


@pytest.mark.asyncio
async def test_runtime_emits_failed_progress_without_error_details():
    registry = TypedToolRegistry()

    async def fail(_payload, _context):
        raise RuntimeError("secret implementation detail")

    registry.register(
        ToolDefinition(identifier="rag.search", side_effect=ToolSideEffect.READ_ONLY),
        input_model=SearchInput,
        output_model=SearchOutput,
        handler=fail,
    )
    events = []

    async def sink(event):
        events.append(event)

    with pytest.raises(RuntimeError):
        await AgentRuntime(provider=ToolThenAnswer(), tools=registry).run(
            AgentDefinitionConfig(
                key="test",
                name="Test",
                model_name="test",
                tool_ids=["rag.search"],
            ),
            run_id="run-1",
            user_id="user-1",
            tenant_id="user-1",
            messages=[AiMessage(role=AiMessageRole.USER, content="find requirements")],
            progress_sink=sink,
        )
    assert [event.type for event in events] == ["tool.started", "tool.failed"]
    assert "secret" not in (events[1].message or "")


@pytest.mark.asyncio
async def test_dynamic_sources_survive_checkpoint_roundtrip():
    registry = TypedToolRegistry()
    registry.register(
        ToolDefinition(identifier="rag.search"),
        input_model=SearchInput,
        output_model=SearchOutput,
        handler=search,
    )
    state, _ = await AgentRuntime(provider=ToolThenAnswer(), tools=registry).run(
        AgentDefinitionConfig(key="test", name="Test", model_name="test", tool_ids=["rag.search"]),
        run_id="run-1",
        user_id="user-1",
        tenant_id="user-1",
        messages=[],
        initial_sources=[{"id": "attached", "title": "attachment.pdf"}],
    )
    restored = _state_from_json(_state_to_json(state))
    assert restored.sources == [
        {"id": "attached", "title": "attachment.pdf"},
        {
            "id": "chunk-1",
            "title": "requirements.pdf",
            "snippet": "bounded evidence",
            "sourceType": "document",
        },
    ]
