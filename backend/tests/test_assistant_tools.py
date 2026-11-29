"""Assistant module tools use the shared registry and approval policy."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.core.processing_policy import ProcessingPolicy
from backend.modules.agents.contracts import (
    ApprovalRequirement,
    ToolApprovalRequired,
    ToolExecutionContext,
    ToolSideEffect,
)
from backend.modules.agents.tools import build_default_tool_registry
from backend.modules.ai import assistant
from backend.modules.ai.contracts import (
    AiMessage,
    AiMessageRole,
    AiProviderResponse,
    AiToolCall,
)
from backend.modules.projects.tools import UpdateTaskInput


def test_project_and_speech_tools_are_registered() -> None:
    registry = build_default_tool_registry()
    identifiers = {schema["name"] for schema in registry.schemas()}
    assert {
        "projects.list",
        "projects.get",
        "projects.list_tasks",
        "projects.get_task",
        "projects.create_task",
        "projects.update_task",
        "projects.move_task",
        "speech.list_recordings",
        "speech.get_transcript",
    } <= identifiers


def test_project_mutations_require_approval() -> None:
    registry = build_default_tool_registry()
    definition = registry.get("projects.create_task").definition
    assert definition.side_effect is ToolSideEffect.DATA_MODIFYING
    assert definition.approval_requirement is ApprovalRequirement.ALWAYS


@pytest.mark.asyncio
async def test_write_tool_cannot_execute_without_approval() -> None:
    registry = build_default_tool_registry()
    context = ToolExecutionContext(
        user_id="user-1",
        tenant_id="user-1",
        run_id="run-1",
        permissions=frozenset({"ai.tool.write"}),
    )
    with pytest.raises(ToolApprovalRequired):
        await registry.execute(
            "projects.create_task",
            {"project_id": "project-1", "title": "Review transcript"},
            context,
        )


def test_task_update_preserves_omitted_fields() -> None:

    payload = UpdateTaskInput(project_id="project-1", task_id="task-1", status="done")
    changes = payload.model_dump(
        exclude_unset=True,
        exclude={"project_id", "task_id"},
    )
    assert changes == {"status": "done"}
    assert "description" not in changes
    assert "due_date" not in changes
    assert "assignee_id" not in changes


@pytest.mark.asyncio
async def test_assistant_runtime_executes_registered_read_tool(monkeypatch) -> None:
    monkeypatch.setattr(assistant, "_available_read_tools", lambda _registry: ["core.echo"])

    class _Gateway:
        def __init__(self) -> None:
            self.calls = 0

        async def generate_contract(self, request):
            self.calls += 1
            if self.calls == 1:
                return AiProviderResponse(
                    provider_key="test",
                    model=request.model,
                    output_text="",
                    tool_calls=[
                        AiToolCall(
                            name="core.echo",
                            arguments={"value": "tool-result"},
                        )
                    ],
                )
            return AiProviderResponse(
                provider_key="test",
                model=request.model,
                output_text="final answer",
            )

    gateway = _Gateway()
    state = await assistant.run_read_tool_turn(
        gateway=gateway,
        system_prompt="system",
        messages=[AiMessage(role=AiMessageRole.USER, content="list things")],
        model="test-model",
        provider_key="test",
        run_id="run-1",
        user=SimpleNamespace(id="user-1", is_admin=False),
        policy=ProcessingPolicy.CLOUD_ALLOWED,
    )
    assert gateway.calls == 2
    assert state.status == "completed"
    assert state.output_text == "final answer"
    assert state.tool_calls == 1
