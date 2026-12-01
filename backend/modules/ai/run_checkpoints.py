"""Durable checkpoints and approvals for the unified assistant run."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from backend.core.config import settings
from backend.core.db.session import SessionLocal
from backend.modules.agents.contracts import AgentRunState
from backend.modules.agents.workflow import _state_to_json
from backend.modules.ai.models import AiWorkflowRun
from backend.modules.ai.repository import AiRepository

APPROVAL_TTL_SECONDS = settings.AI_APPROVAL_TTL_SECONDS


def assistant_workflow_key(run_id: str) -> str:
    return f"assistant:{run_id}"


async def load_assistant_workflow(run_id: str) -> AiWorkflowRun | None:
    async with SessionLocal() as db:
        return await AiRepository(db).get_workflow_by_idempotency_key(
            assistant_workflow_key(run_id)
        )


class AssistantCheckpointWriter:
    """Persist assistant run state without keeping a request transaction open."""

    def __init__(
        self,
        *,
        user_id: str,
        run_id: str,
        conversation_id: str,
        config: dict,
    ) -> None:
        self.user_id = user_id
        self.run_id = run_id
        self.conversation_id = conversation_id
        self.config = config
        self.workflow_id: str | None = None

    async def __call__(self, state: AgentRunState) -> None:
        state_json = _state_to_json(state)
        state_json["assistant_config"] = {
            **self.config,
            "run_id": self.run_id,
            "conversation_id": self.conversation_id,
        }
        async with SessionLocal() as db:
            repo = AiRepository(db)
            workflow = await repo.get_workflow_by_idempotency_key(
                assistant_workflow_key(self.run_id)
            )
            if workflow is None:
                workflow = await repo.create_workflow_run(
                    user_id=self.user_id,
                    tenant_id=self.user_id,
                    agent_definition_id=None,
                    status="running",
                    current_step=state.step,
                    state_json=state_json,
                    checkpoint_json={"sequence": state.checkpoint_sequence},
                    idempotency_key=assistant_workflow_key(self.run_id),
                    resume_token=uuid4().hex,
                )
                self.workflow_id = workflow.id
            if state.approval is not None and state.approval.approval_id is None:
                expires_at = datetime.now(UTC) + timedelta(seconds=APPROVAL_TTL_SECONDS)
                approval = await repo.create_tool_approval(
                    workflow_run_id=workflow.id,
                    tool_identifier=state.approval.tool_identifier,
                    tool_version=state.approval.tool_version,
                    parameters_hash=state.approval.parameters_hash,
                    tenant_id=state.approval.tenant_id,
                    execution_context_hash=state.approval.parameters_hash,
                    status="pending",
                    expires_at=expires_at,
                )
                state.approval = state.approval.model_copy(
                    update={"approval_id": approval.id, "expires_at": expires_at.isoformat()}
                )
                state_json = _state_to_json(state)
                state_json["assistant_config"] = {
                    **self.config,
                    "run_id": self.run_id,
                    "conversation_id": self.conversation_id,
                }
            persisted = await repo.transition_workflow(
                workflow.id,
                expected_statuses={"pending", "running", "awaiting_approval"},
                values={
                    "status": state.status,
                    "current_step": state.step,
                    "input_tokens": state.input_tokens,
                    "output_tokens": state.output_tokens,
                    "estimated_cost_micros": state.estimated_cost_micros,
                    "state_json": state_json,
                    "checkpoint_json": {"sequence": state.checkpoint_sequence},
                    "last_error": state.last_error,
                },
            )
            if not persisted:
                await db.rollback()
                raise RuntimeError("Assistant run is no longer active")
            await repo.create_workflow_checkpoint(
                workflow_run_id=workflow.id,
                sequence=state.checkpoint_sequence,
                status=state.status,
                state_json=state_json,
            )
            await db.commit()
            self.workflow_id = workflow.id
