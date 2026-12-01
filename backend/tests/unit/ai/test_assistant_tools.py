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
    ToolExecutionContext,
    ToolExecutionDenied,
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
from backend.modules.ai.errors import AiProviderError
from backend.modules.mcp import tools as mcp_tools
from backend.modules.projects.tools import UpdateTaskInput
from backend.modules.speech import tools as speech_tools


@pytest.mark.asyncio
async def test_mcp_mode_without_selected_account_never_exposes_all_accounts(monkeypatch):
    register = AsyncMock(return_value=["core.echo"])
    monkeypatch.setattr(mcp_tools, "register_mcp_tools", register)
    with pytest.raises(AiProviderError):
        await assistant.run_read_tool_turn(
            gateway=SimpleNamespace(
                generate_contract=AsyncMock(
                    return_value=AiProviderResponse(
                        provider_key="test", model="test", output_text="answer"
                    )
                )
            ),
            system_prompt="",
            model="test",
            provider_key="test",
            messages=[AiMessage(role=AiMessageRole.USER, content="hello")],
            run_id="run",
            user=SimpleNamespace(id="user", is_admin=False),
            policy=ProcessingPolicy.CLOUD_ALLOWED,
            assistant_mode="mcp",
        )
    register.assert_not_awaited()


@pytest.mark.asyncio
async def test_selected_mcp_account_does_not_parse_prompt_as_a_server(monkeypatch):
    register = AsyncMock(return_value=["core.echo"])
    monkeypatch.setattr(mcp_tools, "register_mcp_tools", register)
    gateway = SimpleNamespace(
        generate_contract=AsyncMock(
            return_value=AiProviderResponse(provider_key="test", model="test", output_text="answer")
        )
    )
    await assistant.run_read_tool_turn(
        gateway=gateway,
        system_prompt="private context",
        model="test",
        provider_key="test",
        messages=[
            AiMessage(role=AiMessageRole.USER, content="private history"),
            AiMessage(role=AiMessageRole.USER, content="find issues"),
        ],
        run_id="run",
        user=SimpleNamespace(id="user", is_admin=False),
        policy=ProcessingPolicy.CLOUD_ALLOWED,
        assistant_mode="mcp",
        mcp_connection_id="selected",
    )
    assert register.await_args.kwargs["server_name"] is None
    request = gateway.generate_contract.await_args.args[0]
    assert [
        message.content for message in request.messages if message.role == AiMessageRole.USER
    ] == ["find issues"]
    assert "private context" not in request.messages[0].content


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
    with pytest.raises(ToolExecutionDenied, match="Organization access denied"):
        await speech_tools.list_recordings(
            speech_tools.ListRecordingsInput(organization_id="organization"), context
        )
    repo.list_recordings.assert_not_awaited()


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
async def test_assistant_selects_tools_without_keyword_routing():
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
