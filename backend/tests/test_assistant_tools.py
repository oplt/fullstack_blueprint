"""Assistant module tools use the shared registry and approval policy."""

from __future__ import annotations

import pytest

from backend.modules.agents.contracts import (
    ApprovalRequirement,
    ToolApprovalRequired,
    ToolExecutionContext,
    ToolSideEffect,
)
from backend.modules.agents.tools import build_default_tool_registry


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
    )
    with pytest.raises(ToolApprovalRequired):
        await registry.execute(
            "projects.create_task",
            {"project_id": "project-1", "title": "Review transcript"},
            context,
        )
