"""Immutable approval claiming and scope revalidation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.agents.contracts import AgentRunState, ToolApprovalRequest
from backend.modules.agents.workflow import _state_to_json
from backend.modules.ai import approval_service
from backend.modules.identity.organizations.repository import OrganizationsRepository
from fastapi import HTTPException


class _Session:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.execute = AsyncMock()
        self.get = AsyncMock(return_value=None)
        self.scalar = AsyncMock(return_value=None)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


def _state(*, approval_id: str = "approval-1", parameters_hash: str = "hash") -> AgentRunState:
    return AgentRunState(
        run_id="run-1",
        organization_id=None,
        processing_policy="cloud_allowed",
        approval=ToolApprovalRequest(
            approval_id=approval_id,
            tool_identifier="projects.create_task",
            tool_version=1,
            parameters_hash=parameters_hash,
            tenant_id="user-1",
            run_id="run-1",
            expires_at="later",
        ),
    )


def _workflow(state: AgentRunState, *, organization_id: str | None = None):
    state.organization_id = organization_id
    payload = _state_to_json(state)
    payload["assistant_config"] = {
        "model": "test",
        "provider_key": "local",
        "system_prompt": "system",
        "processing_policy": "cloud_allowed",
        "conversation_id": "conversation-1",
        "organization_id": organization_id,
    }
    return SimpleNamespace(
        id="workflow-1", user_id="user-1", tenant_id="user-1", state_json=payload
    )


class _Repo:
    def __init__(self, *, workflow, approval, session: _Session) -> None:
        self.workflow = workflow
        self.approval = approval
        self.session = session
        self.expired = AsyncMock(return_value=True)
        self.approved = AsyncMock(return_value=True)
        self.executing = AsyncMock(return_value=True)
        self.transition = AsyncMock(return_value=True)
        self.rejected = AsyncMock(return_value=True)

    async def get_workflow_by_idempotency_key(self, _key):
        return self.workflow

    async def get_tool_approval(self, _approval_id):
        return self.approval

    async def expire_tool_approval(self, *_args):
        return await self.expired()

    async def approve_tool_approval(self, *_args):
        return await self.approved()

    async def mark_tool_approval_executing(self, *_args, **_kwargs):
        return await self.executing()

    async def reject_tool_approval(self, *_args):
        return await self.rejected()

    async def transition_workflow(self, *_args, **_kwargs):
        return await self.transition()


def _install(monkeypatch, repo: _Repo, session: _Session) -> None:
    monkeypatch.setattr(approval_service, "SessionLocal", lambda: session)
    monkeypatch.setattr(approval_service, "AiRepository", lambda _db: repo)
    monkeypatch.setattr(
        approval_service,
        "AiStreamService",
        lambda _db: SimpleNamespace(persist_message=AsyncMock()),
    )


def _approval(
    *,
    expires_at: datetime | None = None,
    parameters_hash: str = "hash",
    status: str = "pending",
):
    return SimpleNamespace(
        id="approval-1",
        workflow_run_id="workflow-1",
        tenant_id="user-1",
        status=status,
        expires_at=expires_at or (datetime.now(UTC) + timedelta(minutes=5)),
        parameters_hash=parameters_hash,
        tool_identifier="projects.create_task",
        tool_version=1,
    )


@pytest.mark.asyncio
async def test_expired_approval_is_marked_expired(monkeypatch):
    session = _Session()
    repo = _Repo(
        workflow=_workflow(_state()),
        approval=_approval(expires_at=datetime.now(UTC) - timedelta(seconds=1)),
        session=session,
    )
    _install(monkeypatch, repo, session)

    with pytest.raises(HTTPException) as error:
        await approval_service._claim_decision(
            run_id="run-1",
            approval_id="approval-1",
            user=SimpleNamespace(id="user-1"),
            approved=True,
        )
    assert error.value.status_code == 409
    repo.expired.assert_awaited_once()
    repo.approved.assert_not_awaited()
    assert session.commits == 1


@pytest.mark.asyncio
async def test_approval_must_match_the_pending_action(monkeypatch):
    session = _Session()
    repo = _Repo(
        workflow=_workflow(_state(parameters_hash="original")),
        approval=_approval(parameters_hash="changed"),
        session=session,
    )
    _install(monkeypatch, repo, session)

    with pytest.raises(HTTPException) as error:
        await approval_service._claim_decision(
            run_id="run-1",
            approval_id="approval-1",
            user=SimpleNamespace(id="user-1"),
            approved=True,
        )
    assert error.value.status_code == 409
    repo.approved.assert_not_awaited()


@pytest.mark.asyncio
async def test_disabled_capability_blocks_approval(monkeypatch):
    session = _Session()
    repo = _Repo(workflow=_workflow(_state()), approval=_approval(), session=session)
    _install(monkeypatch, repo, session)
    monkeypatch.setattr(approval_service, "assistant_tool_enabled", lambda _identifier: False)

    with pytest.raises(HTTPException) as error:
        await approval_service._claim_decision(
            run_id="run-1",
            approval_id="approval-1",
            user=SimpleNamespace(id="user-1"),
            approved=True,
        )
    assert error.value.status_code == 409
    repo.approved.assert_not_awaited()


@pytest.mark.asyncio
async def test_revoked_organization_membership_blocks_approval(monkeypatch):
    session = _Session()
    repo = _Repo(
        workflow=_workflow(_state(), organization_id="org-1"),
        approval=_approval(),
        session=session,
    )
    _install(monkeypatch, repo, session)
    monkeypatch.setattr(
        OrganizationsRepository,
        "get_membership",
        AsyncMock(return_value=None),
    )

    with pytest.raises(HTTPException) as error:
        await approval_service._claim_decision(
            run_id="run-1",
            approval_id="approval-1",
            user=SimpleNamespace(id="user-1"),
            approved=True,
        )
    assert error.value.status_code == 403
    repo.approved.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejection_cancels_without_execution(monkeypatch):
    session = _Session()
    repo = _Repo(workflow=_workflow(_state()), approval=_approval(), session=session)
    _install(monkeypatch, repo, session)

    claimed = await approval_service._claim_decision(
        run_id="run-1", approval_id="approval-1", user=SimpleNamespace(id="user-1"), approved=False
    )
    assert claimed is None
    repo.rejected.assert_awaited_once()
    repo.transition.assert_awaited_once()
    repo.approved.assert_not_awaited()
    assert session.commits == 1


@pytest.mark.asyncio
async def test_approval_is_claimed_exactly_once(monkeypatch):
    session = _Session()
    repo = _Repo(workflow=_workflow(_state()), approval=_approval(), session=session)
    _install(monkeypatch, repo, session)

    claimed = await approval_service._claim_decision(
        run_id="run-1", approval_id="approval-1", user=SimpleNamespace(id="user-1"), approved=True
    )
    assert claimed is not None
    assert claimed.workflow_id == "workflow-1"
    assert claimed.approval_id == "approval-1"
    assert claimed.policy.value == "cloud_allowed"
    repo.approved.assert_awaited_once()
    repo.executing.assert_awaited_once()
    repo.transition.assert_awaited_once()
    assert session.commits == 1


@pytest.mark.asyncio
async def test_already_decided_approval_is_rejected(monkeypatch):
    session = _Session()
    repo = _Repo(
        workflow=_workflow(_state()),
        approval=_approval(status="approved"),
        session=session,
    )
    _install(monkeypatch, repo, session)

    with pytest.raises(HTTPException) as error:
        await approval_service._claim_decision(
            run_id="run-1",
            approval_id="approval-1",
            user=SimpleNamespace(id="user-1"),
            approved=True,
        )
    assert error.value.status_code == 409
    repo.approved.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value", [("run_id", "other-run"), ("tenant_id", "other-user")])
async def test_approval_scope_tampering_is_rejected(monkeypatch, field, value):
    session = _Session()
    state = _state()
    state.approval = state.approval.model_copy(update={field: value})
    repo = _Repo(workflow=_workflow(state), approval=_approval(), session=session)
    _install(monkeypatch, repo, session)
    with pytest.raises(HTTPException) as error:
        await approval_service._claim_decision(
            run_id="run-1",
            approval_id="approval-1",
            user=SimpleNamespace(id="user-1"),
            approved=True,
        )
    assert error.value.status_code == 409
    repo.approved.assert_not_awaited()


@pytest.mark.asyncio
async def test_resumption_preserves_initial_state_and_project_scope(monkeypatch):
    claimed = SimpleNamespace(
        state=_state(),
        config={"project_id": "project-1", "document_ids": ["doc-1"]},
        policy=approval_service.ProcessingPolicy.LOCAL_ONLY,
        organization_id=None,
        workflow_id="workflow-1",
        approval_id="approval-1",
        parameters_hash="hash",
        conversation_id="conversation-1",
    )
    monkeypatch.setattr(approval_service, "SessionLocal", _Session)
    gateway = SimpleNamespace(
        select=lambda **_kwargs: (SimpleNamespace(key="local"), None, "model")
    )
    monkeypatch.setattr(approval_service, "AiModelGateway", lambda: gateway)
    monkeypatch.setattr(approval_service, "resolve_assistant_scope", AsyncMock())
    monkeypatch.setattr(
        approval_service,
        "AiStreamService",
        lambda _db: SimpleNamespace(ensure_conversation=AsyncMock()),
    )
    configs = []
    monkeypatch.setattr(
        approval_service, "AssistantCheckpointWriter", lambda **kwargs: configs.append(kwargs)
    )
    monkeypatch.setattr(approval_service, "PostgresExecutionLedger", lambda **_kwargs: None)

    async def execute(**kwargs):
        state = kwargs["initial_state"]
        state.completed_tool_call_ids.append("call-1")
        state.status = "completed"
        return state, None

    monkeypatch.setattr(
        approval_service,
        "AssistantOrchestrator",
        lambda **_kwargs: SimpleNamespace(execute=execute),
    )
    final, _, _ = await approval_service._resume_approved(
        run_id="run-1", user=SimpleNamespace(id="user-1"), approved=claimed
    )
    assert claimed.state.completed_tool_call_ids == []
    assert approval_service._approved_action_executed(claimed.state, final)
    assert configs[0]["config"]["project_id"] == "project-1"
    assert configs[0]["config"]["document_ids"] == ["doc-1"]
    assert approval_service.resolve_assistant_scope.await_args.kwargs["document_ids"] == ("doc-1",)


@pytest.mark.asyncio
async def test_completed_approval_persists_dynamic_citations(monkeypatch):
    db = _Session()
    db.scalar = AsyncMock(return_value=None)
    persist = AsyncMock()
    monkeypatch.setattr(approval_service, "SessionLocal", lambda: db)
    monkeypatch.setattr(
        approval_service, "AiStreamService", lambda _: SimpleNamespace(persist_message=persist)
    )
    state = _state()
    state.sources = [{"id": "chunk-1", "title": "requirements.pdf"}]
    await approval_service._persist_completed_run(
        run_id="run-1", user_id="user-1", conversation_id="conversation-1", state=state
    )
    assert persist.await_args.kwargs["sources"] == [{"id": "chunk-1", "title": "requirements.pdf"}]


@pytest.mark.asyncio
async def test_preview_returns_current_exact_operation_without_claiming(monkeypatch):
    session = _Session()
    state = _state()
    state.pending_tool_call = {
        "name": "projects.create_task",
        "arguments": {"project_id": "project-1", "title": "Exact task"},
    }
    repo = _Repo(workflow=_workflow(state), approval=_approval(), session=session)
    _install(monkeypatch, repo, session)
    monkeypatch.setattr(approval_service, "resolve_assistant_scope", AsyncMock())
    preview = await approval_service.AssistantApprovalService(SimpleNamespace(id="user-1")).preview(
        run_id="run-1", approval_id="approval-1"
    )
    assert preview["parameters"] == {"project_id": "project-1", "title": "Exact task"}
    repo.approved.assert_not_awaited()


@pytest.mark.asyncio
async def test_repeat_approval_returns_recorded_terminal_outcome(monkeypatch):
    session = _Session()
    session.scalar = AsyncMock(return_value=SimpleNamespace(output_text="created task"))
    repo = _Repo(
        workflow=_workflow(_state()),
        approval=_approval(status="completed"),
        session=session,
    )
    _install(monkeypatch, repo, session)

    status, _approval_id, output = await approval_service._prior_decision(
        run_id="run-1", approval_id="approval-1", user_id="user-1", approved=True
    )
    assert status == "completed"
    assert output == "created task"


@pytest.mark.asyncio
async def test_opposing_decision_after_execution_is_a_conflict(monkeypatch):
    session = _Session()
    repo = _Repo(
        workflow=_workflow(_state()),
        approval=_approval(status="completed"),
        session=session,
    )
    _install(monkeypatch, repo, session)

    with pytest.raises(HTTPException) as error:
        await approval_service._prior_decision(
            run_id="run-1", approval_id="approval-1", user_id="user-1", approved=False
        )
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_executing_approval_requires_reload_not_retry(monkeypatch):
    session = _Session()
    repo = _Repo(
        workflow=_workflow(_state()),
        approval=_approval(status="executing"),
        session=session,
    )
    _install(monkeypatch, repo, session)

    with pytest.raises(HTTPException) as error:
        await approval_service._prior_decision(
            run_id="run-1", approval_id="approval-1", user_id="user-1", approved=True
        )
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_recovery_reconciles_completed_receipt_before_retrying(monkeypatch):
    session = _Session()
    workflow = _workflow(_state())
    session.get = AsyncMock(return_value=workflow)
    repo = _Repo(
        workflow=workflow,
        approval=_approval(status="executing"),
        session=session,
    )
    _install(monkeypatch, repo, session)
    monkeypatch.setattr(
        approval_service,
        "_completed_receipt",
        AsyncMock(return_value=SimpleNamespace(output={})),
    )
    reconcile = AsyncMock()
    monkeypatch.setattr(approval_service, "_reconcile_completed_receipt", reconcile)
    resume = AsyncMock()
    monkeypatch.setattr(approval_service, "_resume_approved", resume)

    recovered = await approval_service._recover_one_approval(
        approval_id="approval-1",
        workflow_id="workflow-1",
        tenant_id="user-1",
        now=datetime.now(UTC),
    )
    assert recovered is True
    reconcile.assert_awaited_once()
    resume.assert_not_awaited()
