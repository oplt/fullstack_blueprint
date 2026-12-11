"""Assistant module tools use the shared registry and approval policy."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.core.processing_policy import PolicyViolation, ProcessingPolicy
from backend.modules.agents.contracts import (
    ApprovalRequirement,
    ToolApprovalRequired,
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolSideEffect,
    TypedToolRegistry,
    immutable_action_hash,
)
from backend.modules.agents.tools import (
    build_default_tool_registry,
    build_diagnostic_tool_registry,
)
from backend.modules.ai import assistant
from backend.modules.ai.assistant_context import AssistantExecutionScope
from backend.modules.ai.contracts import (
    AiMessage,
    AiMessageRole,
    AiProviderResponse,
    AiToolCall,
)
from backend.modules.calendar import tools as calendar_tools
from backend.modules.projects import tools as project_tools
from backend.modules.projects.tools import UpdateTaskInput
from backend.modules.speech import tools as speech_tools
from fastapi import HTTPException
from pydantic import BaseModel, Field


def test_legacy_keyword_and_manual_mcp_helpers_are_removed():
    for name in (
        "needs_tools",
        "explicit_mcp_mode",
        "run_read_tool_turn",
        "_available_read_tools",
    ):
        assert not hasattr(assistant, name)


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


def test_diagnostic_tools_are_not_exposed_to_the_assistant() -> None:
    production = {schema["name"] for schema in build_default_tool_registry().schemas()}
    diagnostic = {schema["name"] for schema in build_diagnostic_tool_registry().schemas()}
    assert "core.echo" not in production
    assert "core.join" not in production
    assert {"core.echo", "core.join"} <= diagnostic


def test_optional_module_tools_respect_feature_flags(monkeypatch) -> None:
    monkeypatch.setattr(settings, "MEETINGS_ENABLED", False)
    monkeypatch.setattr(settings, "NOTES_ENABLED", False)
    monkeypatch.setattr(settings, "CALENDAR_ENABLED", False)
    identifiers = {schema["name"] for schema in build_default_tool_registry().schemas()}
    assert not any(name.startswith(("meetings.", "notes.", "calendar.")) for name in identifiers)

    monkeypatch.setattr(settings, "MEETINGS_ENABLED", True)
    monkeypatch.setattr(settings, "NOTES_ENABLED", True)
    monkeypatch.setattr(settings, "CALENDAR_ENABLED", True)
    identifiers = {schema["name"] for schema in build_default_tool_registry().schemas()}
    assert {
        "meetings.search",
        "meetings.get_summary",
        "meetings.get_decisions",
        "meetings.get_actions",
        "notes.search",
        "notes.get",
        "notes.create",
        "notes.update",
        "calendar.list_events",
        "calendar.check_availability",
        "calendar.create_event",
    } <= identifiers


def test_notes_and_calendar_writes_require_approval() -> None:
    registry = build_default_tool_registry()
    for identifier in ("notes.create", "notes.update", "calendar.create_event"):
        definition = registry.get(identifier).definition
        assert definition.side_effect is ToolSideEffect.DATA_MODIFYING
        assert definition.approval_requirement is ApprovalRequirement.ALWAYS


def test_meeting_tools_are_read_only() -> None:
    registry = build_default_tool_registry()
    for identifier in (
        "meetings.search",
        "meetings.get_summary",
        "meetings.get_decisions",
        "meetings.get_actions",
    ):
        assert registry.get(identifier).definition.side_effect is ToolSideEffect.READ_ONLY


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


@pytest.mark.asyncio
async def test_project_write_uses_bound_transaction(monkeypatch) -> None:
    db = SimpleNamespace()
    task = SimpleNamespace(
        id="task-1",
        project_id="project-1",
        title="Transactional",
        description=None,
        status="todo",
        priority="medium",
        due_date=None,
        assignee_id=None,
        position=0,
    )
    service = SimpleNamespace(create_task=AsyncMock(return_value=(task, None)))
    seen: list[object] = []

    def service_factory(bound_db):
        seen.append(bound_db)
        return service

    monkeypatch.setattr(project_tools, "ProjectsService", service_factory)
    monkeypatch.setattr(
        "backend.modules.identity.repository.IdentityRepository.get_user_by_id",
        AsyncMock(
            return_value=SimpleNamespace(id="user-1", email="user@example.test", full_name=None)
        ),
    )
    context = ToolExecutionContext(
        user_id="user-1",
        tenant_id="user-1",
        run_id="run-1",
        permissions=frozenset({"ai.tool.write"}),
        db=db,
    )
    output = await project_tools.create_task(
        project_tools.CreateTaskInput(project_id="project-1", title="Transactional"),
        context,
    )
    assert output.task["id"] == "task-1"
    assert seen == [db]
    assert service.create_task.await_args.kwargs["commit"] is False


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
async def test_private_transcript_tool_blocks_cloud_provider(monkeypatch) -> None:
    db = SimpleNamespace(close=AsyncMock())
    repo = SimpleNamespace(
        get_transcript_for_user=AsyncMock(
            return_value=SimpleNamespace(
                id="transcript",
                recording_id="recording",
                text="private text",
            )
        ),
        get_recording=AsyncMock(
            return_value=SimpleNamespace(
                retention="private",
                metadata_json={},
            )
        ),
        list_segments=AsyncMock(),
    )
    monkeypatch.setattr(speech_tools, "_speech_repo", AsyncMock(return_value=(db, lambda _: repo)))
    monkeypatch.setattr(
        "backend.modules.identity.organizations.policy.resolve_for_organization",
        AsyncMock(return_value=ProcessingPolicy.CLOUD_ALLOWED),
    )
    context = ToolExecutionContext(
        user_id="user",
        tenant_id="user",
        run_id="run",
        provider_key="openai",
    )

    with pytest.raises(PolicyViolation):
        await speech_tools.get_transcript(
            speech_tools.TranscriptInput(transcript_id="transcript"), context
        )

    repo.list_segments.assert_not_awaited()
    db.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_speech_tool_revalidates_organization_membership(monkeypatch) -> None:
    db = SimpleNamespace(close=AsyncMock())
    repo = SimpleNamespace(list_recordings=AsyncMock())
    monkeypatch.setattr(speech_tools, "_speech_repo", AsyncMock(return_value=(db, lambda _: repo)))
    monkeypatch.setattr(
        "backend.modules.identity.organizations.repository.OrganizationsRepository.get_membership",
        AsyncMock(return_value=None),
    )
    context = ToolExecutionContext(user_id="user", tenant_id="other", run_id="run")
    with pytest.raises(ToolExecutionDenied, match="outside the run scope"):
        await speech_tools.list_recordings(
            speech_tools.ListRecordingsInput(organization_id="organization"), context
        )
    repo.list_recordings.assert_not_awaited()

    scoped = ToolExecutionContext(
        user_id="user",
        tenant_id="other",
        organization_id="organization",
        run_id="run",
    )
    with pytest.raises(ToolExecutionDenied, match="Organization access denied"):
        await speech_tools.list_recordings(
            speech_tools.ListRecordingsInput(organization_id="organization"), scoped
        )
    repo.list_recordings.assert_not_awaited()


def _tool_gateway(responses):
    class _Gateway:
        def __init__(self) -> None:
            self.calls = 0
            self.models = SimpleNamespace(route=lambda *_args, **_kwargs: object())

        async def generate_contract(self, request):
            response = responses[min(self.calls, len(responses) - 1)]
            self.calls += 1
            return AiProviderResponse(
                provider_key="test",
                model=request.model,
                output_text=response.get("text", ""),
                tool_calls=[
                    AiToolCall(name=name, arguments=arguments)
                    for name, arguments in response.get("tools", [])
                ],
            )

    return _Gateway()


@pytest.mark.asyncio
async def test_assistant_selects_tools_without_keyword_routing(monkeypatch):
    monkeypatch.setattr(assistant, "build_default_tool_registry", build_diagnostic_tool_registry)
    gateway = _tool_gateway(
        [
            {"tools": [("core.echo", {"value": "selected by model"})]},
            {"text": "final answer"},
        ]
    )
    state = await assistant.run_assistant_turn(
        gateway=gateway,
        system_prompt="system",
        messages=[AiMessage(role=AiMessageRole.USER, content="hello")],
        model="test-model",
        provider_key="test",
        run_id="run-auto",
        user=SimpleNamespace(id="user-1", is_admin=False),
        policy=ProcessingPolicy.CLOUD_ALLOWED,
    )
    assert state.status == "completed"
    assert state.output_text == "final answer"
    assert state.tool_calls == 1
    assert gateway.calls == 2


@pytest.mark.asyncio
async def test_assistant_write_tool_pauses_for_approval():
    gateway = _tool_gateway(
        [
            {
                "tools": [
                    (
                        "projects.create_task",
                        {"project_id": "project-1", "title": "Approve me"},
                    )
                ]
            }
        ]
    )
    state = await assistant.run_assistant_turn(
        gateway=gateway,
        system_prompt="system",
        messages=[AiMessage(role=AiMessageRole.USER, content="create a task")],
        model="test-model",
        provider_key="test",
        run_id="run-approval",
        user=SimpleNamespace(id="user-1", is_admin=False),
        policy=ProcessingPolicy.CLOUD_ALLOWED,
    )
    assert state.status == "awaiting_approval"
    assert state.approval is not None
    assert state.approval.tool_identifier == "projects.create_task"
    assert gateway.calls == 1


def test_rag_search_is_discoverable_only_when_enabled(monkeypatch):
    monkeypatch.setattr(settings, "RAG_ENABLED", True)
    registry = build_default_tool_registry()
    assert "rag.search" in {schema["name"] for schema in registry.schemas()}
    descriptor = registry.descriptors(["rag.search"])[0]
    assert descriptor.side_effect is ToolSideEffect.READ_ONLY
    assert descriptor.required_permissions == frozenset({"ai.tool.read"})


@pytest.mark.asyncio
async def test_discovery_omits_schemas_without_execution_permission(monkeypatch):
    monkeypatch.setattr(settings, "AI_MCP_ENABLED", False)
    scope = AssistantExecutionScope(
        user_id="user-1",
        tenant_id="user-1",
        organization_id=None,
        permissions=frozenset({"ai.tool.read"}),
    )
    toolset = await assistant.discover_assistant_tools(
        SimpleNamespace(id="user-1", is_admin=False), scope=scope
    )
    assert toolset.tool_ids
    assert all(
        descriptor.required_permissions.issubset({"ai.tool.read"})
        for descriptor in toolset.descriptors
    )
    assert "projects.create_task" not in toolset.tool_ids


def test_equivalent_default_arguments_share_execution_identity():
    class Input(BaseModel):
        limit: int = Field(default=10, ge=1, le=20)

    registry = TypedToolRegistry()
    registry.register(
        ToolDefinition(identifier="test.defaults", version=1),
        input_model=Input,
        output_model=Input,
        handler=AsyncMock(),
    )
    context = ToolExecutionContext(
        user_id="user-1",
        tenant_id="user-1",
        organization_id="org-1",
        run_id="run-1",
        permissions=frozenset({"ai.tool.read"}),
    )
    tool = registry.get("test.defaults")
    _, omitted = tool.validate_action({}, context)
    _, explicit = tool.validate_action({"limit": 10}, context)
    assert omitted == explicit

    other_org = context.model_copy(update={"organization_id": "org-2"})
    _, different_scope = tool.validate_action({"limit": 10}, other_org)
    assert different_scope != explicit
    assert (
        immutable_action_hash(
            tool_identifier="test.defaults",
            tool_version=1,
            parameters={"limit": 10},
            tenant_id="user-1",
            organization_id="org-1",
            run_id="run-1",
        )
        == explicit
    )


def _discovery_registry(identifiers: list[str]):
    class _Input(BaseModel):
        pass

    registry = TypedToolRegistry()
    for identifier in identifiers:
        registry.register(
            ToolDefinition(
                identifier=identifier,
                version=1,
                description=identifier,
                required_permissions=frozenset({"ai.tool.read"}),
            ),
            input_model=_Input,
            output_model=_Input,
            handler=AsyncMock(),
        )
    return registry


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_explicit_mcp_account_cannot_fall_back_to_native_tools(monkeypatch, enabled):
    from backend.modules.mcp import tools  # noqa: PLC0415

    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "INTEGRATIONS_ENABLED", True)
    monkeypatch.setattr(settings, "AI_MCP_ENABLED", enabled)
    monkeypatch.setattr(tools, "register_mcp_tools", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        assistant, "build_default_tool_registry", lambda: _discovery_registry(["notes.search"])
    )
    with pytest.raises(HTTPException) as exc:
        await assistant.discover_assistant_tools(
            SimpleNamespace(id="user-1", is_admin=False), mcp_connection_id="chosen"
        )
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_discovery_omits_personal_only_tools_in_organization_scope(monkeypatch):
    monkeypatch.setattr(settings, "AI_MCP_ENABLED", False)
    monkeypatch.setattr(settings, "PROJECTS_ENABLED", True)
    monkeypatch.setattr(settings, "CALENDAR_ENABLED", True)
    monkeypatch.setattr(settings, "NOTES_ENABLED", True)
    monkeypatch.setattr(
        assistant,
        "build_default_tool_registry",
        lambda: _discovery_registry(["projects.list", "calendar.list_events", "notes.search"]),
    )
    scope = AssistantExecutionScope(
        user_id="user-1",
        tenant_id="user-1",
        organization_id="org-1",
        permissions=frozenset({"ai.tool.read"}),
    )
    toolset = await assistant.discover_assistant_tools(
        SimpleNamespace(id="user-1", is_admin=False), scope=scope
    )
    assert "projects.list" not in toolset.tool_ids
    assert "calendar.list_events" not in toolset.tool_ids
    assert "notes.search" in toolset.tool_ids


@pytest.mark.asyncio
async def test_pending_approval_tools_reserve_cap_slots(monkeypatch):
    monkeypatch.setattr(settings, "AI_MCP_ENABLED", False)
    monkeypatch.setattr(settings, "ASSISTANT_MAX_TOOLS", 2)
    monkeypatch.setattr(
        assistant,
        "build_default_tool_registry",
        lambda: _discovery_registry(["test.aaa", "test.bbb", "test.zzz"]),
    )
    scope = AssistantExecutionScope(
        user_id="user-1",
        tenant_id="user-1",
        organization_id=None,
        permissions=frozenset({"ai.tool.read"}),
    )
    toolset = await assistant.discover_assistant_tools(
        SimpleNamespace(id="user-1", is_admin=False),
        scope=scope,
        prompt="unrelated words",
        required_tools=[{"identifier": "test.zzz", "version": 1}],
        enforce_required=True,
    )
    assert "test.zzz" in toolset.tool_ids


@pytest.mark.asyncio
async def test_pending_tool_version_change_requires_review(monkeypatch):
    monkeypatch.setattr(settings, "AI_MCP_ENABLED", False)
    monkeypatch.setattr(
        assistant,
        "build_default_tool_registry",
        lambda: _discovery_registry(["test.zzz"]),
    )
    scope = AssistantExecutionScope(
        user_id="user-1",
        tenant_id="user-1",
        organization_id=None,
        permissions=frozenset({"ai.tool.read"}),
    )
    with pytest.raises(HTTPException) as error:
        await assistant.discover_assistant_tools(
            SimpleNamespace(id="user-1", is_admin=False),
            scope=scope,
            required_tools=[{"identifier": "test.zzz", "version": 2}],
            enforce_required=True,
        )
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_project_handlers_fail_closed_in_organization_scope():
    context = ToolExecutionContext(
        user_id="user-1",
        tenant_id="user-1",
        organization_id="org-1",
        run_id="run-1",
        permissions=frozenset({"ai.tool.read", "ai.tool.write"}),
    )
    with pytest.raises(ToolExecutionDenied, match="personal-only"):
        await project_tools.list_projects(project_tools.ListProjectsInput(), context)


@pytest.mark.asyncio
async def test_calendar_handlers_fail_closed_in_organization_scope():
    context = ToolExecutionContext(
        user_id="user-1",
        tenant_id="user-1",
        organization_id="org-1",
        run_id="run-1",
        permissions=frozenset({"ai.tool.read"}),
    )
    with pytest.raises(ToolExecutionDenied, match="personal-only"):
        await calendar_tools._user(None, context)
