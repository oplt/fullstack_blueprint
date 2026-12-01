"""Durable approval decisions and resumption for assistant runs."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select

from backend.core.db.session import SessionLocal
from backend.core.processing_policy import resolve_policy, use_policy
from backend.modules.agents.contracts import AgentRunState
from backend.modules.agents.workflow import _state_from_json
from backend.modules.ai.assistant import AssistantOrchestrator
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


class _ApprovedRun:
    __slots__ = ("config", "conversation_id", "parameters_hash", "state")

    def __init__(
        self,
        parameters_hash: str,
        state: AgentRunState,
        config: dict,
        conversation_id: str,
    ) -> None:
        self.parameters_hash = parameters_hash
        self.state = state
        self.config = config
        self.conversation_id = conversation_id


async def _claim_decision(
    *, run_id: str, approval_id: str, user: User, approved: bool
) -> _ApprovedRun | None:
    async with SessionLocal() as db:
        repo = AiRepository(db)
        workflow = await repo.get_workflow_by_idempotency_key(assistant_workflow_key(run_id))
        if workflow is None or workflow.user_id != user.id:
            raise HTTPException(status_code=404, detail="Assistant run not found")
        approval = await repo.get_tool_approval(approval_id)
        if (
            approval is None
            or approval.workflow_run_id != workflow.id
            or approval.tenant_id != user.id
        ):
            raise HTTPException(status_code=404, detail="Approval not found")
        now = datetime.now(UTC)
        if approval.status != "pending" or approval.expires_at <= now:
            raise HTTPException(status_code=409, detail="Approval is expired or already decided")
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
        state_json = dict(workflow.state_json)
        config = dict(state_json.get("assistant_config") or {})
        conversation_id = config.pop("conversation_id", None)
        config.pop("run_id", None)
        if not conversation_id:
            raise HTTPException(status_code=409, detail="Assistant run has no conversation")
        return _ApprovedRun(
            parameters_hash=approval.parameters_hash,
            state=_state_from_json(state_json),
            config=config,
            conversation_id=conversation_id,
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
    policy = resolve_policy(requested=config.get("processing_policy"))
    checkpoint = AssistantCheckpointWriter(
        user_id=user.id,
        run_id=run_id,
        conversation_id=approved.conversation_id,
        config={
            "model": selected_model,
            "provider_key": provider.key,
            "system_prompt": config.get("system_prompt", ""),
            "processing_policy": config.get("processing_policy"),
            "mcp_connection_id": config.get("mcp_connection_id"),
        },
    )
    orchestrator = AssistantOrchestrator(gateway=gateway, user=user, policy=policy)
    try:
        with use_policy(policy):
            state, _response = await orchestrator.execute(
                system_prompt=config.get("system_prompt", ""),
                messages=[],
                model=selected_model,
                provider_key=provider.key,
                run_id=run_id,
                mcp_connection_id=config.get("mcp_connection_id"),
                approved_action_hashes=frozenset({approved.parameters_hash}),
                initial_state=approved.state,
                checkpoint=checkpoint,
            )
    except AiProviderError as exc:
        raise HTTPException(
            status_code=502, detail="Approved action could not be completed"
        ) from exc
    return state, provider.key, selected_model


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
        )
        await db.commit()


class AssistantApprovalService:
    def __init__(self, user: User) -> None:
        self.user = user

    async def decide(
        self, *, run_id: str, approval_id: str, approved: bool
    ) -> tuple[str, str, str | None]:
        claimed = await _claim_decision(
            run_id=run_id, approval_id=approval_id, user=self.user, approved=approved
        )
        if claimed is None:
            return "rejected", approval_id, None
        state, _provider, _model = await _resume_approved(
            run_id=run_id, user=self.user, approved=claimed
        )
        if state.status == "awaiting_approval" and state.approval is not None:
            return "awaiting_approval", state.approval.approval_id or "", None
        if state.status != "completed":
            raise HTTPException(status_code=502, detail="Approved action did not complete")
        await _persist_completed_run(
            run_id=run_id,
            user_id=self.user.id,
            conversation_id=claimed.conversation_id,
            state=state,
        )
        return "completed", approval_id, state.output_text or ""
