"""Durable approval decisions and resumption for assistant runs."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select

from backend.core.db.session import SessionLocal
from backend.core.processing_policy import (
    ProcessingPolicy,
    allows_cloud_text,
    provider_is_remote,
    resolve_policy,
    use_policy,
)
from backend.modules.agents.contracts import AgentRunState
from backend.modules.agents.execution_ledger import PostgresExecutionLedger
from backend.modules.agents.workflow import _state_from_json
from backend.modules.ai.assistant import AssistantOrchestrator, assistant_tool_enabled
from backend.modules.ai.assistant_context import resolve_assistant_scope
from backend.modules.ai.contracts import AiTaskType
from backend.modules.ai.errors import AiProviderError
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.models import AiRun
from backend.modules.ai.repository import AiRepository
from backend.modules.ai.run_checkpoints import (
    AssistantCheckpointWriter,
    assistant_workflow_key,
)
from backend.modules.ai.streaming import AiStreamService
from backend.modules.identity.models import User
from backend.modules.identity.organizations.policy import resolve_for_organization
from backend.modules.identity.organizations.repository import OrganizationsRepository


class _ApprovedRun:
    __slots__ = (
        "approval_id",
        "config",
        "conversation_id",
        "organization_id",
        "parameters_hash",
        "policy",
        "state",
        "tool_identifier",
        "tool_version",
        "workflow_id",
    )

    def __init__(  # noqa: PLR0913
        self,
        *,
        approval_id: str,
        parameters_hash: str,
        state: AgentRunState,
        config: dict,
        conversation_id: str,
        workflow_id: str,
        organization_id: str | None,
        policy: ProcessingPolicy,
        tool_identifier: str,
        tool_version: int,
    ) -> None:
        self.approval_id = approval_id
        self.parameters_hash = parameters_hash
        self.state = state
        self.config = config
        self.conversation_id = conversation_id
        self.workflow_id = workflow_id
        self.organization_id = organization_id
        self.policy = policy
        self.tool_identifier = tool_identifier
        self.tool_version = tool_version


async def _owned_approval(repo, run_id: str, approval_id: str, user_id: str):
    workflow = await repo.get_workflow_by_idempotency_key(assistant_workflow_key(run_id))
    if workflow is None or workflow.user_id != user_id or workflow.tenant_id != user_id:
        raise HTTPException(status_code=404, detail="Assistant run not found")
    approval = await repo.get_tool_approval(approval_id)
    if approval is None or approval.workflow_run_id != workflow.id or approval.tenant_id != user_id:
        raise HTTPException(status_code=404, detail="Approval not found")
    return workflow, approval


def _validate_pending(state, approval, run_id, user_id, organization_id) -> None:
    pending = state.approval
    if (
        pending is None
        or pending.approval_id != approval.id
        or pending.parameters_hash != approval.parameters_hash
        or pending.tool_identifier != approval.tool_identifier
        or pending.tool_version != approval.tool_version
        or pending.tenant_id != user_id
        or pending.run_id != run_id
        or state.run_id != run_id
        or state.organization_id != organization_id
    ):
        raise HTTPException(
            status_code=409, detail="Approval no longer matches the proposed action"
        )


async def _claim_decision(  # noqa: C901, PLR0912
    *, run_id: str, approval_id: str, user: User, approved: bool
) -> _ApprovedRun | None:
    async with SessionLocal() as db:
        repo = AiRepository(db)
        workflow, approval = await _owned_approval(repo, run_id, approval_id, user.id)
        now = datetime.now(UTC)
        if approval.status == "expired" or approval.expires_at <= now:
            if approval.status == "pending":
                await repo.expire_tool_approval(approval.id, now)
                await db.commit()
            raise HTTPException(status_code=409, detail="Approval is expired or already decided")
        if approval.status != "pending":
            raise HTTPException(status_code=409, detail="Approval is expired or already decided")
        state = _state_from_json(dict(workflow.state_json))
        config = dict((workflow.state_json or {}).get("assistant_config") or {})
        _validate_pending(state, approval, run_id, user.id, config.get("organization_id"))
        if not assistant_tool_enabled(approval.tool_identifier):
            raise HTTPException(
                status_code=409,
                detail="The requested capability is disabled",
            )
        organization_id = config.get("organization_id")
        if organization_id:
            membership = await OrganizationsRepository(db).get_membership(organization_id, user.id)
            if membership is None:
                raise HTTPException(status_code=403, detail="Organization access denied")
            policy = resolve_policy(
                organization_policy=await resolve_for_organization(db, organization_id),
                requested=config.get("processing_policy"),
            )
        else:
            policy = resolve_policy(requested=config.get("processing_policy"))
        config["processing_policy"] = policy.value
        conversation_id = config.pop("conversation_id", None)
        config.pop("run_id", None)
        if not conversation_id:
            raise HTTPException(status_code=409, detail="Assistant run has no conversation")
        if not approved:
            if not await repo.reject_tool_approval(approval.id, workflow.id, user.id, now):
                raise HTTPException(
                    status_code=409, detail="Approval is expired or already decided"
                )
            await repo.transition_workflow(
                workflow.id,
                expected_statuses={"awaiting_approval"},
                values={"status": "cancelled", "completed_at": now},
            )
            await db.commit()
            return None
        if not await repo.approve_tool_approval(approval.id, workflow.id, user.id, now):
            raise HTTPException(status_code=409, detail="Approval is expired or already decided")
        if not await repo.mark_tool_approval_executing(approval.id, workflow.id, user.id):
            await db.rollback()
            raise HTTPException(status_code=409, detail="Approval could not be claimed")
        if not await repo.transition_workflow(
            workflow.id,
            expected_statuses={"awaiting_approval"},
            values={"status": "running", "last_error": None},
        ):
            await db.rollback()
            raise HTTPException(
                status_code=409, detail="Assistant run is no longer awaiting approval"
            )
        await db.commit()
        return _ApprovedRun(
            approval_id=approval.id,
            parameters_hash=approval.parameters_hash,
            state=state,
            config=config,
            conversation_id=conversation_id,
            workflow_id=workflow.id,
            organization_id=organization_id,
            policy=policy,
            tool_identifier=approval.tool_identifier,
            tool_version=approval.tool_version,
        )


async def _resume_approved(
    *, run_id: str, user: User, approved: _ApprovedRun
) -> tuple[AgentRunState, str, str]:
    gateway = AiModelGateway()
    config = approved.config
    try:
        provider, _spec, selected_model = gateway.select(
            task=AiTaskType.GENERATION,
            provider_key=config.get("provider_key"),
            model=config.get("model"),
        )
    except AiProviderError as exc:
        raise HTTPException(status_code=503, detail="AI provider is unavailable") from exc
    if not allows_cloud_text(approved.policy) and provider_is_remote(
        provider.key, base_url=getattr(provider, "base_url", None)
    ):
        raise HTTPException(status_code=409, detail="This context requires local AI processing")
    async with SessionLocal() as db:
        scope = await resolve_assistant_scope(
            db,
            user,
            organization_id=approved.organization_id,
            project_id=config.get("project_id"),
            document_ids=tuple(config["document_ids"])
            if config.get("document_ids") is not None
            else None,
        )
    if config.get("restricted_external_context"):
        scope = replace(scope, restricted_external_context=True)
    checkpoint = AssistantCheckpointWriter(
        user_id=user.id,
        run_id=run_id,
        conversation_id=approved.conversation_id,
        config={
            "model": selected_model,
            "provider_key": provider.key,
            "system_prompt": config.get("system_prompt", ""),
            "processing_policy": approved.policy.value,
            "organization_id": approved.organization_id,
            "project_id": config.get("project_id"),
            "document_ids": config.get("document_ids"),
            "mcp_connection_id": config.get("mcp_connection_id"),
            "restricted_external_context": scope.restricted_external_context is True,
            "input_source": config.get("input_source", "text"),
        },
    )
    ledger = PostgresExecutionLedger(
        workflow_id=approved.workflow_id,
        run_id=run_id,
        approval_id=approved.approval_id,
    )
    orchestrator = AssistantOrchestrator(
        gateway=gateway,
        user=user,
        policy=approved.policy,
        scope=scope,
    )
    try:
        with use_policy(approved.policy):
            state, _response = await orchestrator.execute(
                system_prompt=config.get("system_prompt", ""),
                messages=[],
                model=selected_model,
                provider_key=provider.key,
                run_id=run_id,
                mcp_connection_id=config.get("mcp_connection_id"),
                approved_action_hashes=frozenset({approved.parameters_hash}),
                initial_state=deepcopy(approved.state),
                checkpoint=checkpoint,
                ledger=ledger,
                audit_sink=ledger,
            )
    except AiProviderError as exc:
        raise HTTPException(
            status_code=502, detail="Approved action could not be completed"
        ) from exc
    return state, provider.key, selected_model


async def _finish_approval(approval_id: str, status: str) -> None:
    async with SessionLocal() as db:
        await AiRepository(db).finish_tool_approval(approval_id, status)
        await db.commit()


def _approved_action_executed(initial: AgentRunState, final: AgentRunState) -> bool:
    return len(final.completed_tool_call_ids) > len(initial.completed_tool_call_ids)


async def _completed_receipt(approved: _ApprovedRun, run_id: str):
    ledger = PostgresExecutionLedger(
        workflow_id=approved.workflow_id,
        run_id=run_id,
        approval_id=approved.approval_id,
    )
    try:
        return await ledger.get(approved.parameters_hash)
    except Exception:
        return None


async def _mark_failure(*, run_id: str, approval_id: str) -> None:
    async with SessionLocal() as db:
        repo = AiRepository(db)
        await repo.finish_tool_approval(approval_id, "failed")
        workflow = await repo.get_workflow_by_idempotency_key(assistant_workflow_key(run_id))
        if workflow is not None:
            await repo.transition_workflow(
                workflow.id,
                expected_statuses={"running", "awaiting_approval"},
                values={
                    "status": "failed",
                    "last_error": "Approved action could not be completed",
                    "completed_at": datetime.now(UTC),
                },
            )
        await db.commit()


async def _persist_completed_run(
    *, run_id: str, user_id: str, conversation_id: str, state: AgentRunState
) -> None:
    output_text = state.output_text or ""
    async with SessionLocal() as db:
        run = await db.scalar(select(AiRun).where(AiRun.id == run_id))
        if run is not None:
            run.status = "completed"
            run.output_text = output_text
            run.input_tokens = state.input_tokens
            run.output_tokens = state.output_tokens
            run.total_tokens = state.input_tokens + state.output_tokens
            run.completed_at = datetime.now(UTC)
        await AiStreamService(db).persist_message(
            conversation_id=conversation_id,
            user_id=user_id,
            role="assistant",
            content=output_text,
            run_id=run_id,
            sources=state.sources,
        )
        await db.commit()


class AssistantApprovalService:
    def __init__(self, user: User) -> None:
        self.user = user

    async def preview(self, *, run_id: str, approval_id: str) -> dict:
        """Read exact pending parameters without consuming or renewing approval."""

        async with SessionLocal() as db:
            repo = AiRepository(db)
            workflow, approval = await _owned_approval(repo, run_id, approval_id, self.user.id)
            if approval.status != "pending" or approval.expires_at <= datetime.now(UTC):
                raise HTTPException(
                    status_code=409, detail="Approval is expired or already decided"
                )
            state = _state_from_json(dict(workflow.state_json))
            config = dict(workflow.state_json.get("assistant_config") or {})
            _validate_pending(state, approval, run_id, self.user.id, config.get("organization_id"))
            call = state.pending_tool_call or {}
            if call.get("name") != approval.tool_identifier or not assistant_tool_enabled(
                approval.tool_identifier
            ):
                raise HTTPException(status_code=409, detail="Pending operation is unavailable")
            parameters = dict(call.get("arguments") or {})
            await resolve_assistant_scope(
                db,
                self.user,
                organization_id=config.get("organization_id"),
                project_id=parameters.get("project_id") or config.get("project_id"),
            )
            return {
                "run_id": run_id,
                "approval_id": approval.id,
                "tool_identifier": approval.tool_identifier,
                "tool_version": approval.tool_version,
                "parameters": parameters,
                "expires_at": approval.expires_at,
            }

    async def decide(
        self, *, run_id: str, approval_id: str, approved: bool
    ) -> tuple[str, str, str | None]:
        claimed = await _claim_decision(
            run_id=run_id, approval_id=approval_id, user=self.user, approved=approved
        )
        if claimed is None:
            return "rejected", approval_id, None
        try:
            state, _provider, _model = await _resume_approved(
                run_id=run_id, user=self.user, approved=claimed
            )
        except asyncio.CancelledError:
            # The request may have been cancelled after a committed write. Leave
            # the approval executing for durable reconciliation rather than
            # falsely recording failure.
            raise
        except HTTPException:
            receipt = await _completed_receipt(claimed, run_id)
            if receipt is not None:
                await _finish_approval(claimed.approval_id, "completed")
                return "completed", approval_id, None
            await _mark_failure(run_id=run_id, approval_id=claimed.approval_id)
            raise
        except Exception as exc:
            receipt = await _completed_receipt(claimed, run_id)
            if receipt is not None:
                await _finish_approval(claimed.approval_id, "completed")
                return "completed", approval_id, None
            await _mark_failure(run_id=run_id, approval_id=claimed.approval_id)
            raise HTTPException(
                status_code=502, detail="Approved action could not be completed"
            ) from exc
        if state.status == "awaiting_approval" and state.approval is not None:
            if state.approval.approval_id == claimed.approval_id:
                await _mark_failure(run_id=run_id, approval_id=claimed.approval_id)
                raise HTTPException(
                    status_code=502, detail="Approved action could not be completed"
                )
            status = "completed" if _approved_action_executed(claimed.state, state) else "failed"
            await _finish_approval(claimed.approval_id, status)
            return "awaiting_approval", state.approval.approval_id or "", None
        if state.status != "completed":
            status = "completed" if _approved_action_executed(claimed.state, state) else "failed"
            await _finish_approval(claimed.approval_id, status)
            raise HTTPException(status_code=502, detail="Approved action did not complete")
        await _finish_approval(claimed.approval_id, "completed")
        await _persist_completed_run(
            run_id=run_id,
            user_id=self.user.id,
            conversation_id=claimed.conversation_id,
            state=state,
        )
        return "completed", approval_id, state.output_text or ""
