"""Durable approval decisions and resumption for assistant runs."""

from __future__ import annotations

import asyncio
import logging
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select, update

from backend.core.config import settings
from backend.core.db.session import SessionLocal
from backend.core.processing_policy import (
    ProcessingPolicy,
    allows_cloud_text,
    provider_is_remote,
    resolve_policy,
    strictest,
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
from backend.modules.ai.models import AiRun, AiTurnRequest, AiWorkflowRun
from backend.modules.ai.repository import AiRepository
from backend.modules.ai.run_checkpoints import (
    AssistantCheckpointWriter,
    assistant_workflow_key,
)
from backend.modules.ai.streaming import AiStreamService
from backend.modules.identity.models import User
from backend.modules.identity.organizations.policy import resolve_for_organization
from backend.modules.identity.organizations.repository import OrganizationsRepository
from backend.modules.projects.errors import ProjectError
from backend.modules.speech.context import context_policy as speech_context_policy

logger = logging.getLogger(__name__)


def _approval_error_detail(exc: HTTPException | ProjectError) -> str:
    if isinstance(exc, ProjectError):
        return str(exc)
    return exc.detail if isinstance(exc.detail, str) else "approval_failed"


@dataclass(slots=True)
class AssistantApprovalOutcome:
    status: str
    approval_id: str
    output_text: str | None = None
    sources: list[dict] = field(default_factory=list)
    receipts: list[dict] = field(default_factory=list)
    revision: int | None = None
    error_code: str | None = None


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
        or (
            pending.approval_id,
            pending.parameters_hash,
            pending.tool_identifier,
            pending.tool_version,
            pending.tenant_id,
            pending.run_id,
        )
        != (
            approval.id,
            approval.parameters_hash,
            approval.tool_identifier,
            approval.tool_version,
            user_id,
            run_id,
        )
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
        assistant_run_id = config.get("run_id") or (workflow.state_json or {}).get("run_id")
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
            await _set_run_and_turn_terminal(
                db,
                run_id=assistant_run_id,
                status="cancelled",
                error_code="approval_rejected",
                output_text="The proposed action was declined.",
            )
            await AiStreamService(db).persist_message(
                conversation_id=conversation_id,
                user_id=user.id,
                role="assistant",
                content="The proposed action was declined.",
                run_id=assistant_run_id,
                commit=False,
            )
            await db.commit()
            return None
        if not await repo.approve_tool_approval(approval.id, workflow.id, user.id, now):
            raise HTTPException(status_code=409, detail="Approval is expired or already decided")
        lease_expires_at = now + timedelta(seconds=settings.AI_APPROVAL_EXECUTION_LEASE_SECONDS)
        if not await repo.mark_tool_approval_executing(
            approval.id,
            workflow.id,
            user.id,
            lease_expires_at=lease_expires_at,
        ):
            await db.rollback()
            raise HTTPException(status_code=409, detail="Approval could not be claimed")
        if assistant_run_id:
            await db.execute(
                update(AiRun)
                .where(AiRun.id == assistant_run_id, AiRun.status == "awaiting_approval")
                .values(status="running")
            )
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
        # Revalidate the exact speech provenance saved with the approval. A
        # recording/transcript that became private, revoked or deleted must
        # tighten or block resumption before any provider egress.
        policy = approved.policy
        for recording_id, transcript_id in config.get("voice_sources") or []:
            policy = strictest(
                policy,
                await speech_context_policy(
                    db,
                    user.id,
                    recording_id=recording_id,
                    transcript_id=transcript_id,
                    organization_id=approved.organization_id,
                ),
            )
        page_recording_id = config.get("page_recording_id")
        page_transcript_id = config.get("page_transcript_id")
        if page_recording_id or page_transcript_id:
            policy = strictest(
                policy,
                await speech_context_policy(
                    db,
                    user.id,
                    recording_id=page_recording_id,
                    transcript_id=page_transcript_id,
                    organization_id=approved.organization_id,
                ),
            )
        approved.policy = policy
        config["processing_policy"] = policy.value
        try:
            await AiStreamService(db).ensure_conversation(
                user,
                approved.conversation_id,
                scope_metadata={
                    "scope_key": scope.organization_id or "personal",
                    "organization_id": scope.organization_id,
                    "project_id": config.get("project_id"),
                    "document_ids": config.get("document_ids"),
                    "processing_policy": approved.policy.value,
                },
                commit=False,
            )
        except AiProviderError as exc:
            raise HTTPException(
                status_code=409,
                detail="Conversation context no longer matches this workspace",
            ) from exc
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
            "voice_sources": config.get("voice_sources"),
            "page_recording_id": config.get("page_recording_id"),
            "page_transcript_id": config.get("page_transcript_id"),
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


async def _set_run_and_turn_terminal(
    db,
    *,
    run_id: str | None,
    status: str,
    error_code: str | None,
    output_text: str | None = None,
) -> None:
    if not run_id:
        return
    run = await db.get(AiRun, run_id)
    if run is not None and run.status in {"running", "awaiting_approval"}:
        run.status = status
        run.completed_at = datetime.now(UTC)
        if error_code:
            run.error_message = "Approved action outcome recorded"
        if output_text is not None:
            run.output_text = output_text
    await db.execute(
        update(AiTurnRequest)
        .where(AiTurnRequest.run_id == run_id)
        .values(
            status=status,
            error_code=error_code,
            updated_at=datetime.now(UTC),
            lease_expires_at=None,
        )
    )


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


async def _reconcile_completed_receipt(
    approved: _ApprovedRun,
    *,
    run_id: str,
    user_id: str,
    receipt,
) -> str:
    """Report a committed action truthfully when model continuation is gone."""

    state = deepcopy(approved.state)
    state.pending_tool_calls = []
    state.pending_tool_call = None
    state.approval = None
    state.status = "completed"
    state.output_text = (
        "The approved action completed successfully and its durable receipt is "
        "recorded. The assistant could not generate a follow-up explanation."
    )
    if isinstance(receipt.output, dict) and receipt.output.get("sources"):
        state.sources = list(receipt.output.get("sources") or [])
    await _persist_completed_run(
        run_id=run_id,
        user_id=user_id,
        conversation_id=approved.conversation_id,
        state=state,
        approval_id=approved.approval_id,
        workflow_id=approved.workflow_id,
    )
    return state.output_text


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
        await _set_run_and_turn_terminal(
            db,
            run_id=run_id,
            status="failed",
            error_code="approval_failed",
        )
        await db.commit()


async def _persist_completed_run(
    *,
    run_id: str,
    user_id: str,
    conversation_id: str,
    state: AgentRunState,
    approval_id: str | None = None,
    workflow_id: str | None = None,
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
        await _set_run_and_turn_terminal(
            db,
            run_id=run_id,
            status="completed",
            error_code=None,
            output_text=output_text,
        )
        if approval_id:
            await AiRepository(db).finish_tool_approval(approval_id, "completed")
        if workflow_id:
            workflow = await db.get(AiWorkflowRun, workflow_id)
            if workflow is not None and workflow.status in {"running", "awaiting_approval"}:
                workflow.status = "completed"
                workflow.completed_at = datetime.now(UTC)
                workflow.last_error = None
        await AiStreamService(db).persist_message(
            conversation_id=conversation_id,
            user_id=user_id,
            role="assistant",
            content=output_text,
            run_id=run_id,
            sources=state.sources,
            commit=False,
        )
        await db.commit()


async def _outcome(
    *,
    run_id: str,
    approval_id: str,
    status: str,
    output_text: str | None = None,
    error_code: str | None = None,
) -> AssistantApprovalOutcome:
    sources: list[dict] = []
    receipts: list[dict] = []
    revision: int | None = None
    try:
        async with SessionLocal() as db:
            repo = AiRepository(db)
            for message in await repo.list_messages_for_run(run_id):
                if message.role != "assistant" or not isinstance(message.content_json, list):
                    continue
                sources.extend(
                    {key: value for key, value in part.items() if key != "type"}
                    for part in message.content_json
                    if isinstance(part, dict) and part.get("type") == "citation"
                )
            executions = await repo.list_tool_executions_for_approval(approval_id)
            receipts = [
                {
                    "tool_identifier": item.tool_identifier,
                    "tool_version": item.tool_version,
                    "idempotency_key": item.idempotency_key,
                    "status": item.status,
                    "attempts": item.attempts,
                }
                for item in executions[:10]
            ]
            workflow = await repo.get_workflow_by_idempotency_key(assistant_workflow_key(run_id))
            if workflow is not None:
                revision = int((workflow.checkpoint_json or {}).get("sequence", 0))
    except Exception:
        # Enrichment is best-effort; the authoritative status above still wins.
        logger.debug("Approval envelope enrichment degraded", exc_info=True)
    return AssistantApprovalOutcome(
        status=status,
        approval_id=approval_id,
        output_text=output_text,
        sources=sources[:40],
        receipts=receipts,
        revision=revision,
        error_code=error_code,
    )


async def _prior_decision(
    *, run_id: str, approval_id: str, user_id: str, approved: bool
) -> tuple[str, str, str | None] | None:
    """Return a repeat decision when it matches the exact recorded outcome.

    An opposing decision is a conflict. Executing/unknown outcomes are not
    silently re-run; the caller must reload and reconcile first.
    """

    async with SessionLocal() as db:
        repo = AiRepository(db)
        _workflow, approval = await _owned_approval(repo, run_id, approval_id, user_id)
        if approval.status == "pending":
            return None
        if approval.status == "rejected":
            if approved:
                raise HTTPException(status_code=409, detail="Approval was already rejected")
            return "rejected", approval_id, None
        if approval.status in {"executing", "unknown"}:
            raise HTTPException(
                status_code=409,
                detail="Approval outcome is being reconciled; reload before retrying",
            )
        if approval.status in {"completed", "failed"}:
            if not approved:
                raise HTTPException(status_code=409, detail="Approval has already been executed")
            run = await db.scalar(select(AiRun).where(AiRun.id == run_id))
            return approval.status, approval_id, run.output_text if run else None
        raise HTTPException(status_code=409, detail="Approval is no longer pending")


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
            from backend.modules.agents.tools import (  # noqa: PLC0415
                build_default_tool_registry,
            )

            try:
                build_default_tool_registry().get(approval.tool_identifier, approval.tool_version)
            except KeyError:
                raise HTTPException(
                    status_code=409,
                    detail="The approved tool version is no longer available; review again",
                ) from None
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

    async def decide(  # noqa: C901, PLR0911
        self, *, run_id: str, approval_id: str, approved: bool
    ) -> AssistantApprovalOutcome:
        prior = await _prior_decision(
            run_id=run_id, approval_id=approval_id, user_id=self.user.id, approved=approved
        )
        if prior is not None:
            status, decided_id, output = prior
            return await _outcome(
                run_id=run_id,
                approval_id=decided_id,
                status=status,
                output_text=output,
            )
        claimed = await _claim_decision(
            run_id=run_id, approval_id=approval_id, user=self.user, approved=approved
        )
        if claimed is None:
            return await _outcome(
                run_id=run_id,
                approval_id=approval_id,
                status="rejected",
                output_text="The proposed action was declined.",
            )
        try:
            state, _provider, _model = await _resume_approved(
                run_id=run_id, user=self.user, approved=claimed
            )
        except asyncio.CancelledError:
            # The request may have been cancelled after a committed write. Leave
            # the approval executing for durable reconciliation rather than
            # falsely recording failure.
            raise
        except (HTTPException, ProjectError) as exc:
            receipt = await _completed_receipt(claimed, run_id)
            if receipt is not None:
                output = await _reconcile_completed_receipt(
                    claimed,
                    run_id=run_id,
                    user_id=self.user.id,
                    receipt=receipt,
                )
                return await _outcome(
                    run_id=run_id,
                    approval_id=approval_id,
                    status="completed",
                    output_text=output,
                )
            await _mark_failure(run_id=run_id, approval_id=claimed.approval_id)
            return await _outcome(
                run_id=run_id,
                approval_id=approval_id,
                status="failed",
                error_code=_approval_error_detail(exc),
            )
        except Exception:
            receipt = await _completed_receipt(claimed, run_id)
            if receipt is not None:
                output = await _reconcile_completed_receipt(
                    claimed,
                    run_id=run_id,
                    user_id=self.user.id,
                    receipt=receipt,
                )
                return await _outcome(
                    run_id=run_id,
                    approval_id=approval_id,
                    status="completed",
                    output_text=output,
                )
            await _mark_failure(run_id=run_id, approval_id=claimed.approval_id)
            return await _outcome(
                run_id=run_id,
                approval_id=approval_id,
                status="failed",
                error_code="approval_failed",
            )
        if state.status == "awaiting_approval" and state.approval is not None:
            if state.approval.approval_id == claimed.approval_id:
                await _mark_failure(run_id=run_id, approval_id=claimed.approval_id)
                return await _outcome(
                    run_id=run_id,
                    approval_id=approval_id,
                    status="failed",
                    error_code="approval_failed",
                )
            status = "completed" if _approved_action_executed(claimed.state, state) else "failed"
            await _finish_approval(claimed.approval_id, status)
            return await _outcome(
                run_id=run_id,
                approval_id=state.approval.approval_id or "",
                status="awaiting_approval",
            )
        if state.status != "completed":
            status = "completed" if _approved_action_executed(claimed.state, state) else "failed"
            await _finish_approval(claimed.approval_id, status)
            return await _outcome(
                run_id=run_id,
                approval_id=approval_id,
                status=status,
                error_code=None if status == "completed" else "approval_failed",
            )
        await _persist_completed_run(
            run_id=run_id,
            user_id=self.user.id,
            conversation_id=claimed.conversation_id,
            state=state,
            approval_id=claimed.approval_id,
            workflow_id=claimed.workflow_id,
        )
        output = state.output_text or (
            "The approved action completed successfully."
            if _approved_action_executed(claimed.state, state)
            else ""
        )
        return await _outcome(
            run_id=run_id,
            approval_id=approval_id,
            status="completed",
            output_text=output,
        )


def _approved_run_from_rows(workflow, approval, state, config, policy) -> _ApprovedRun:
    return _ApprovedRun(
        approval_id=approval.id,
        parameters_hash=approval.parameters_hash,
        state=state,
        config=dict(config),
        conversation_id=config.get("conversation_id") or "",
        workflow_id=workflow.id,
        organization_id=config.get("organization_id"),
        policy=policy,
        tool_identifier=approval.tool_identifier,
        tool_version=approval.tool_version,
    )


async def _recover_one_approval(  # noqa: C901, PLR0911, PLR0912, PLR0915
    *, approval_id: str, workflow_id: str, tenant_id: str, now: datetime
) -> bool:
    async with SessionLocal() as db:
        repo = AiRepository(db)
        workflow = await db.get(AiWorkflowRun, workflow_id)
        approval = await repo.get_tool_approval(approval_id)
        if (
            workflow is None
            or approval is None
            or approval.status != "executing"
            or approval.tenant_id != tenant_id
        ):
            return False
        if getattr(workflow, "status", "running") == "cancelled":
            await repo.finish_tool_approval(approval.id, "failed")
            await db.commit()
            return True
        state = _state_from_json(dict(workflow.state_json))
        config = dict((workflow.state_json or {}).get("assistant_config") or {})
        policy = resolve_policy(requested=config.get("processing_policy"))
        if config.get("organization_id"):
            policy = strictest(
                policy,
                await resolve_for_organization(db, config["organization_id"]),
            )
        approved = _approved_run_from_rows(workflow, approval, state, config, policy)
        if not approved.conversation_id:
            await repo.finish_tool_approval(approval.id, "failed")
            workflow.status = "failed"
            workflow.last_error = "Assistant run has no conversation"
            workflow.completed_at = now
            await db.commit()
            return True
        receipt = await _completed_receipt(approved, state.run_id)
        if receipt is not None:
            await _reconcile_completed_receipt(
                approved,
                run_id=state.run_id,
                user_id=tenant_id,
                receipt=receipt,
            )
            return True
        execution = await repo.get_tool_execution_by_key(approval.parameters_hash)
        if execution is not None and execution.status == "executing":
            await repo.finish_tool_approval(approval.id, "unknown")
            workflow.status = "failed"
            workflow.last_error = "Approved action outcome is unknown; reconcile before retrying"
            workflow.completed_at = now
            await _set_run_and_turn_terminal(
                db,
                run_id=state.run_id,
                status="failed",
                error_code="approval_outcome_unknown",
            )
            await db.commit()
            return True
        lease_expires_at = now + timedelta(seconds=settings.AI_APPROVAL_EXECUTION_LEASE_SECONDS)
        if not await repo.claim_stale_tool_approval(
            approval.id,
            workflow.id,
            tenant_id,
            now=now,
            lease_expires_at=lease_expires_at,
        ):
            return False
        await db.commit()
    async with SessionLocal() as db:
        from backend.modules.identity.repository import IdentityRepository  # noqa: PLC0415

        user = await IdentityRepository(db).get_user_by_id(tenant_id)
    if user is None:
        await _mark_failure(run_id=state.run_id, approval_id=approval_id)
        return False
    try:
        final_state, _provider, _model = await _resume_approved(
            run_id=state.run_id, user=user, approved=approved
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        receipt = await _completed_receipt(approved, state.run_id)
        if receipt is not None:
            await _reconcile_completed_receipt(
                approved,
                run_id=state.run_id,
                user_id=tenant_id,
                receipt=receipt,
            )
            return True
        await _mark_failure(run_id=state.run_id, approval_id=approval_id)
        return False
    if final_state.status == "awaiting_approval" and final_state.approval is not None:
        if final_state.approval.approval_id == approval_id:
            await _mark_failure(run_id=state.run_id, approval_id=approval_id)
            return False
        status = "completed" if _approved_action_executed(state, final_state) else "failed"
        await _finish_approval(approval_id, status)
        return True
    if final_state.status != "completed":
        status = "completed" if _approved_action_executed(state, final_state) else "failed"
        await _finish_approval(approval_id, status)
        return False
    await _persist_completed_run(
        run_id=state.run_id,
        user_id=tenant_id,
        conversation_id=approved.conversation_id,
        state=final_state,
        approval_id=approval_id,
        workflow_id=workflow_id,
    )
    return True


async def recover_executing_assistant_approvals(*, limit: int = 100) -> int:
    """Resume or terminalize approvals whose execution lease expired.

    A completed receipt is reconciled first. Unknown outcomes are marked and
    never replayed. Only a provably rolled-back action is resumed once.
    """

    now = datetime.now(UTC)
    async with SessionLocal() as db:
        approvals = await AiRepository(db).list_stale_executing_approvals(now=now, limit=limit)
        snapshot = [(item.id, item.workflow_run_id, item.tenant_id) for item in approvals]
    recovered = 0
    for approval_id, workflow_id, tenant_id in snapshot:
        try:
            if await _recover_one_approval(
                approval_id=approval_id,
                workflow_id=workflow_id,
                tenant_id=tenant_id,
                now=now,
            ):
                recovered += 1
        except Exception:
            from backend.modules.ai import metrics  # noqa: PLC0415

            metrics.agent_context_degraded_total.labels(source="approval_recovery").inc()
    return recovered


def recover_executing_assistant_approvals_sync(*, limit: int = 100) -> None:
    asyncio.run(recover_executing_assistant_approvals(limit=limit))
