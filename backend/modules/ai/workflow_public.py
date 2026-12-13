"""Typed operations for agent workflows and their tool execution ledger."""

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.ai.models import (
    AiAgentDefinition,
    AiToolApproval,
    AiToolExecution,
    AiWorkflowRun,
)
from backend.modules.ai.repository import AiRepository


@dataclass(frozen=True, slots=True)
class AgentDefinitionInput:
    user_id: str
    tenant_id: str
    key: str
    name: str
    version: int
    instructions: str
    provider_key: str
    model_name: str
    tool_ids_json: list[str]
    configuration_json: dict[str, Any]
    max_steps: int
    max_tool_calls: int
    max_tokens: int
    max_cost_micros: int | None
    timeout_seconds: float


@dataclass(frozen=True, slots=True)
class AgentDefinitionSnapshot:
    id: str
    user_id: str
    tenant_id: str | None
    key: str
    name: str
    version: int
    instructions: str
    provider_key: str
    model_name: str
    tool_ids_json: list[str]
    configuration_json: dict[str, Any]
    max_steps: int
    max_tool_calls: int
    max_tokens: int
    max_cost_micros: int | None
    timeout_seconds: float
    is_active: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class WorkflowRunInput:
    user_id: str
    tenant_id: str
    agent_definition_id: str
    status: str
    state_json: dict[str, Any]
    checkpoint_json: dict[str, Any]
    idempotency_key: str
    resume_token: str


@dataclass(frozen=True, slots=True)
class WorkflowCheckpointInput:
    workflow_run_id: str
    sequence: int
    status: str
    state_json: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolCallAuditInput:
    run_id: str
    tool_name: str
    arguments_json: dict[str, Any]
    result_json: dict[str, Any]
    status: str
    idempotency_key: str
    completed_at: datetime


@dataclass(frozen=True, slots=True)
class WorkflowRunSnapshot:
    id: str
    user_id: str
    tenant_id: str
    agent_definition_id: str | None
    status: str
    current_step: int
    state_json: dict[str, Any]
    checkpoint_json: dict[str, Any]
    input_tokens: int
    output_tokens: int
    estimated_cost_micros: int
    cancellation_requested: bool
    last_error: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


@dataclass(frozen=True, slots=True)
class ToolApprovalInput:
    workflow_run_id: str
    tool_identifier: str
    tool_version: int
    parameters_hash: str
    tenant_id: str
    execution_context_hash: str
    status: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class ToolApprovalSnapshot:
    id: str
    workflow_run_id: str
    tool_identifier: str
    tool_version: int
    parameters_hash: str
    tenant_id: str
    execution_context_hash: str
    status: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class ToolExecutionInput:
    workflow_run_id: str
    tool_identifier: str
    tool_version: int
    input_hash: str
    idempotency_key: str
    side_effect: str
    approval_id: str | None
    status: str
    attempts: int
    input_json: dict[str, Any]
    output_json: dict[str, Any] | None = None
    error_message: str | None = None
    completed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ToolExecutionSnapshot:
    workflow_run_id: str
    tool_identifier: str
    tool_version: int
    input_hash: str
    idempotency_key: str
    status: str
    attempts: int
    output_json: dict[str, Any] | None
    receipt_json: dict[str, Any] | None
    error_message: str | None
    completed_at: datetime | None


def _definition(row: AiAgentDefinition) -> AgentDefinitionSnapshot:
    return AgentDefinitionSnapshot(
        id=row.id,
        user_id=row.user_id,
        tenant_id=row.tenant_id,
        key=row.key,
        name=row.name,
        version=row.version,
        instructions=row.instructions,
        provider_key=row.provider_key,
        model_name=row.model_name,
        tool_ids_json=list(row.tool_ids_json or []),
        configuration_json=dict(row.configuration_json or {}),
        max_steps=row.max_steps,
        max_tool_calls=row.max_tool_calls,
        max_tokens=row.max_tokens,
        max_cost_micros=row.max_cost_micros,
        timeout_seconds=row.timeout_seconds,
        is_active=row.is_active,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _workflow(row: AiWorkflowRun) -> WorkflowRunSnapshot:
    return WorkflowRunSnapshot(
        id=row.id,
        user_id=row.user_id,
        tenant_id=row.tenant_id,
        agent_definition_id=row.agent_definition_id,
        status=row.status,
        current_step=row.current_step,
        state_json=dict(row.state_json or {}),
        checkpoint_json=dict(row.checkpoint_json or {}),
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        estimated_cost_micros=row.estimated_cost_micros,
        cancellation_requested=row.cancellation_requested,
        last_error=row.last_error,
        created_at=row.created_at,
        updated_at=row.updated_at,
        completed_at=row.completed_at,
    )


def _approval(row: AiToolApproval) -> ToolApprovalSnapshot:
    return ToolApprovalSnapshot(
        id=row.id,
        workflow_run_id=row.workflow_run_id,
        tool_identifier=row.tool_identifier,
        tool_version=row.tool_version,
        parameters_hash=row.parameters_hash,
        tenant_id=row.tenant_id,
        execution_context_hash=row.execution_context_hash,
        status=row.status,
        expires_at=row.expires_at,
    )


def _execution(row: AiToolExecution) -> ToolExecutionSnapshot:
    return ToolExecutionSnapshot(
        workflow_run_id=row.workflow_run_id,
        tool_identifier=row.tool_identifier,
        tool_version=row.tool_version,
        input_hash=row.input_hash,
        idempotency_key=row.idempotency_key,
        status=row.status,
        attempts=row.attempts,
        output_json=dict(row.output_json) if row.output_json is not None else None,
        receipt_json=dict(row.receipt_json) if row.receipt_json is not None else None,
        error_message=row.error_message,
        completed_at=row.completed_at,
    )


class WorkflowOperations:
    """AI-owned workflow operations; ORM rows never cross this interface."""

    def __init__(self, db: AsyncSession):
        self._repository = AiRepository(db)

    async def list_definitions(self, user_id: str) -> list[AgentDefinitionSnapshot]:
        rows = await self._repository.list_agent_definitions_for_user(user_id)
        return [_definition(row) for row in rows]

    async def create_definition(self, command: AgentDefinitionInput) -> AgentDefinitionSnapshot:
        row = await self._repository.create_agent_definition(**asdict(command))
        return _definition(row)

    async def get_definition(
        self, user_id: str, definition_id: str
    ) -> AgentDefinitionSnapshot | None:
        row = await self._repository.get_agent_definition_for_user(user_id, definition_id)
        return _definition(row) if row is not None else None

    async def get_workflow_by_idempotency_key(
        self, idempotency_key: str
    ) -> WorkflowRunSnapshot | None:
        row = await self._repository.get_workflow_by_idempotency_key(idempotency_key)
        return _workflow(row) if row is not None else None

    async def create_workflow(self, command: WorkflowRunInput) -> WorkflowRunSnapshot:
        row = await self._repository.create_workflow_run(**asdict(command))
        return _workflow(row)

    async def get_workflow_for_user(
        self, user_id: str, workflow_id: str
    ) -> WorkflowRunSnapshot | None:
        row = await self._repository.get_workflow_for_user(user_id, workflow_id)
        return _workflow(row) if row is not None else None

    async def transition_workflow(
        self, workflow_id: str, *, expected_statuses: set[str], values: dict[str, Any]
    ) -> bool:
        return await self._repository.transition_workflow(
            workflow_id, expected_statuses=expected_statuses, values=values
        )

    async def set_workflow_result(
        self,
        workflow_id: str,
        *,
        status: str,
        completed_at: datetime,
        last_error: str | None = None,
    ) -> None:
        await self._repository.set_workflow_result(
            workflow_id, status=status, last_error=last_error, completed_at=completed_at
        )

    async def create_checkpoint(self, command: WorkflowCheckpointInput) -> None:
        await self._repository.create_workflow_checkpoint(**asdict(command))

    async def create_approval(self, command: ToolApprovalInput) -> ToolApprovalSnapshot:
        row = await self._repository.create_tool_approval(**asdict(command))
        return _approval(row)

    async def get_approval(self, approval_id: str) -> ToolApprovalSnapshot | None:
        row = await self._repository.get_tool_approval(approval_id)
        return _approval(row) if row is not None else None

    async def approve_tool_approval(
        self, approval_id: str, workflow_id: str, user_id: str, decided_at: datetime
    ) -> bool:
        return await self._repository.approve_tool_approval(
            approval_id, workflow_id, user_id, decided_at
        )

    async def get_tool_execution(
        self, idempotency_key: str, *, for_update: bool = False
    ) -> ToolExecutionSnapshot | None:
        row = await self._repository.get_tool_execution_by_key(
            idempotency_key, for_update=for_update
        )
        return _execution(row) if row is not None else None

    async def create_tool_execution(
        self, command: ToolExecutionInput
    ) -> ToolExecutionSnapshot:
        row = await self._repository.create_tool_execution(**asdict(command))
        return _execution(row)

    async def update_tool_execution(
        self,
        idempotency_key: str,
        *,
        status: str,
        input_hash: str,
        attempts: int,
        output_json: dict[str, Any] | None,
        receipt_json: dict[str, Any] | None,
        error_message: str | None,
        completed_at: datetime | None,
    ) -> None:
        await self._repository.update_tool_execution(
            idempotency_key,
            status=status,
            input_hash=input_hash,
            attempts=attempts,
            output_json=output_json,
            receipt_json=receipt_json,
            error_message=error_message,
            completed_at=completed_at,
        )

    async def create_tool_call_audit(self, command: ToolCallAuditInput) -> None:
        await self._repository.create_tool_call_if_absent(**asdict(command))
