"""AI persistence repository facade."""
# pylint: disable=too-many-public-methods

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.pagination import DEFAULT_PAGE_LIMIT, list_scalars, paginate_scalars
from backend.modules.ai.models import (
    AiAgentDefinition,
    AiArtifact,
    AiConversation,
    AiConversationMessage,
    AiEvaluationCase,
    AiEvaluationDataset,
    AiEvaluationRun,
    AiEvaluationRunItem,
    AiFeedback,
    AiMessagePart,
    AiPromptTemplate,
    AiPromptVersion,
    AiReviewItem,
    AiRun,
    AiRunStep,
    AiToolApproval,
    AiToolCallRecord,
    AiToolExecution,
    AiUsageRecord,
    AiWorkflowCheckpoint,
    AiWorkflowRun,
)

MAX_EVALUATION_ATTEMPTS = 3


class AiRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_prompt_templates_for_user(
        self,
        user_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[AiPromptTemplate], int]:
        stmt = (
            select(AiPromptTemplate)
            .where(AiPromptTemplate.user_id == user_id)
            .order_by(AiPromptTemplate.updated_at.desc())
        )
        return await paginate_scalars(self.db, stmt, limit=limit, offset=offset)

    async def get_prompt_template_for_user(
        self, user_id: str, template_id: str
    ) -> AiPromptTemplate | None:
        result = await self.db.execute(
            select(AiPromptTemplate).where(
                AiPromptTemplate.user_id == user_id,
                AiPromptTemplate.id == template_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_prompt_template_by_key_for_user(
        self, user_id: str, key: str
    ) -> AiPromptTemplate | None:
        result = await self.db.execute(
            select(AiPromptTemplate).where(
                AiPromptTemplate.user_id == user_id,
                AiPromptTemplate.key == key,
            )
        )
        return result.scalar_one_or_none()

    async def create_prompt_template(self, **kwargs) -> AiPromptTemplate:
        template = AiPromptTemplate(**kwargs)
        self.db.add(template)
        await self.db.flush()
        return template

    async def overview_summaries(self, user_id: str):
        templates = await list_scalars(
            self.db,
            select(AiPromptTemplate)
            .where(AiPromptTemplate.user_id == user_id)
            .order_by(AiPromptTemplate.updated_at.desc()),
            limit=DEFAULT_PAGE_LIMIT,
        )
        runs = await list_scalars(
            self.db,
            select(AiRun).where(AiRun.user_id == user_id).order_by(AiRun.created_at.desc()),
            limit=10,
        )
        datasets = await list_scalars(
            self.db,
            select(AiEvaluationDataset)
            .where(AiEvaluationDataset.user_id == user_id)
            .order_by(AiEvaluationDataset.updated_at.desc()),
            limit=DEFAULT_PAGE_LIMIT,
        )
        return templates, runs, datasets

    async def latest_prompt_version_number(self, template_id: str) -> int:
        number = await self.db.scalar(
            select(func.max(AiPromptVersion.version_number)).where(
                AiPromptVersion.prompt_template_id == template_id
            )
        )
        return number or 0

    async def list_prompt_versions(
        self,
        template_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[AiPromptVersion], int]:
        stmt = (
            select(AiPromptVersion)
            .where(AiPromptVersion.prompt_template_id == template_id)
            .order_by(AiPromptVersion.version_number.desc())
        )
        return await paginate_scalars(self.db, stmt, limit=limit, offset=offset)

    async def select_prompt_version(self, template: AiPromptTemplate) -> AiPromptVersion | None:
        """Resolve within one template, without paging or counting its versions."""
        stmt = select(AiPromptVersion).where(AiPromptVersion.prompt_template_id == template.id)
        if template.active_version_id:
            active = await self.db.scalar(
                stmt.where(AiPromptVersion.id == template.active_version_id)
            )
            if active is not None:
                return active
        latest = stmt.order_by(AiPromptVersion.version_number.desc()).limit(1)
        published = await self.db.scalar(latest.where(AiPromptVersion.is_published.is_(True)))
        return published if published is not None else await self.db.scalar(latest)

    async def get_prompt_version(self, version_id: str) -> AiPromptVersion | None:
        result = await self.db.execute(
            select(AiPromptVersion).where(AiPromptVersion.id == version_id)
        )
        return result.scalar_one_or_none()

    async def create_prompt_version(self, **kwargs) -> AiPromptVersion:
        version = AiPromptVersion(**kwargs)
        self.db.add(version)
        await self.db.flush()
        return version

    async def create_run(self, **kwargs) -> AiRun:
        run = AiRun(**kwargs)
        self.db.add(run)
        await self.db.flush()
        return run

    async def create_conversation(self, **kwargs) -> AiConversation:
        conversation = AiConversation(**kwargs)
        self.db.add(conversation)
        await self.db.flush()
        return conversation

    async def get_conversation_for_user(
        self, user_id: str, conversation_id: str
    ) -> AiConversation | None:
        result = await self.db.execute(
            select(AiConversation).where(
                AiConversation.user_id == user_id,
                AiConversation.id == conversation_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_messages_for_run(self, run_id: str) -> list[AiConversationMessage]:
        result = await self.db.execute(
            select(AiConversationMessage)
            .where(AiConversationMessage.run_id == run_id)
            .order_by(AiConversationMessage.sequence)
        )
        return list(result.scalars().all())

    async def create_message(self, **kwargs) -> AiConversationMessage:
        message = AiConversationMessage(**kwargs)
        self.db.add(message)
        await self.db.flush()
        return message

    async def create_message_part(self, **kwargs) -> AiMessagePart:
        part = AiMessagePart(**kwargs)
        self.db.add(part)
        await self.db.flush()
        return part

    async def create_run_step(self, **kwargs) -> AiRunStep:
        step = AiRunStep(**kwargs)
        self.db.add(step)
        await self.db.flush()
        return step

    async def create_tool_call(self, **kwargs) -> AiToolCallRecord:
        tool_call = AiToolCallRecord(**kwargs)
        self.db.add(tool_call)
        await self.db.flush()
        return tool_call

    async def get_tool_call_by_key(self, idempotency_key: str) -> AiToolCallRecord | None:
        result = await self.db.execute(
            select(AiToolCallRecord).where(AiToolCallRecord.idempotency_key == idempotency_key)
        )
        return result.scalar_one_or_none()

    async def create_tool_call_if_absent(self, **kwargs) -> None:
        await self.db.execute(
            insert(AiToolCallRecord)
            .values(**kwargs)
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
        )

    async def create_artifact(self, **kwargs) -> AiArtifact:
        artifact = AiArtifact(**kwargs)
        self.db.add(artifact)
        await self.db.flush()
        return artifact

    async def create_usage_record(self, **kwargs) -> AiUsageRecord:
        await self.db.execute(
            insert(AiUsageRecord)
            .values(**kwargs)
            .on_conflict_do_nothing(constraint="uq_ai_usage_record_run")
        )
        usage = await self.db.scalar(
            select(AiUsageRecord).where(AiUsageRecord.run_id == kwargs["run_id"])
        )
        if usage is None:
            raise RuntimeError("Usage record was not persisted")
        return usage

    async def create_agent_definition(self, **kwargs) -> AiAgentDefinition:
        definition = AiAgentDefinition(**kwargs)
        self.db.add(definition)
        await self.db.flush()
        return definition

    async def list_agent_definitions_for_user(self, user_id: str) -> list[AiAgentDefinition]:
        result = await self.db.execute(
            select(AiAgentDefinition)
            .where(AiAgentDefinition.user_id == user_id, AiAgentDefinition.is_active.is_(True))
            .order_by(AiAgentDefinition.updated_at.desc())
        )
        return list(result.scalars().all())

    async def get_agent_definition_for_user(
        self, user_id: str, definition_id: str
    ) -> AiAgentDefinition | None:
        result = await self.db.execute(
            select(AiAgentDefinition).where(
                AiAgentDefinition.user_id == user_id,
                AiAgentDefinition.id == definition_id,
                AiAgentDefinition.is_active.is_(True),
            )
        )
        return result.scalar_one_or_none()

    async def get_workflow_by_idempotency_key(self, idempotency_key: str) -> AiWorkflowRun | None:
        result = await self.db.execute(
            select(AiWorkflowRun).where(AiWorkflowRun.idempotency_key == idempotency_key)
        )
        return result.scalar_one_or_none()

    async def transition_workflow(
        self,
        workflow_id: str,
        *,
        expected_statuses: set[str],
        values: dict,
    ) -> bool:
        result = await self.db.execute(
            update(AiWorkflowRun)
            .where(
                AiWorkflowRun.id == workflow_id,
                AiWorkflowRun.status.in_(expected_statuses),
                AiWorkflowRun.cancellation_requested.is_(False),
            )
            .values(**values)
            .returning(AiWorkflowRun.id)
        )
        return result.scalar_one_or_none() is not None

    async def set_workflow_result(
        self,
        workflow_id: str,
        *,
        status: str,
        last_error: str | None,
        completed_at: datetime,
    ) -> bool:
        result = await self.db.execute(
            update(AiWorkflowRun)
            .where(
                AiWorkflowRun.id == workflow_id,
                AiWorkflowRun.status.in_(
                    {"pending", "running", "awaiting_approval", "completed", "failed"}
                ),
                AiWorkflowRun.cancellation_requested.is_(False),
            )
            .values(status=status, last_error=last_error, completed_at=completed_at)
            .returning(AiWorkflowRun.id)
        )
        return result.scalar_one_or_none() is not None

    async def create_workflow_run(self, **kwargs) -> AiWorkflowRun:
        workflow = AiWorkflowRun(**kwargs)
        self.db.add(workflow)
        await self.db.flush()
        return workflow

    async def get_workflow_for_user(self, user_id: str, workflow_id: str) -> AiWorkflowRun | None:
        result = await self.db.execute(
            select(AiWorkflowRun).where(
                AiWorkflowRun.user_id == user_id,
                AiWorkflowRun.id == workflow_id,
            )
        )
        return result.scalar_one_or_none()

    async def create_workflow_checkpoint(self, **kwargs) -> AiWorkflowCheckpoint:
        checkpoint = AiWorkflowCheckpoint(**kwargs)
        self.db.add(checkpoint)
        await self.db.flush()
        return checkpoint

    async def create_tool_approval(self, **kwargs) -> AiToolApproval:
        approval = AiToolApproval(**kwargs)
        self.db.add(approval)
        await self.db.flush()
        return approval

    async def get_tool_approval(self, approval_id: str) -> AiToolApproval | None:
        result = await self.db.execute(
            select(AiToolApproval).where(AiToolApproval.id == approval_id)
        )
        return result.scalar_one_or_none()

    async def approve_tool_approval(
        self, approval_id: str, workflow_id: str, user_id: str, decided_at
    ) -> bool:
        awaiting_approval = exists(
            select(AiWorkflowRun.id).where(
                AiWorkflowRun.id == workflow_id,
                AiWorkflowRun.status == "awaiting_approval",
                AiWorkflowRun.cancellation_requested.is_(False),
            )
        )
        result = await self.db.execute(
            update(AiToolApproval)
            .where(
                AiToolApproval.id == approval_id,
                AiToolApproval.workflow_run_id == workflow_id,
                AiToolApproval.tenant_id == user_id,
                AiToolApproval.status == "pending",
                AiToolApproval.expires_at > decided_at,
                awaiting_approval,
            )
            .values(status="approved", approved_by_user_id=user_id, decided_at=decided_at)
            .returning(AiToolApproval.id)
        )
        return result.scalar_one_or_none() is not None

    async def reject_tool_approval(
        self, approval_id: str, workflow_id: str, user_id: str, decided_at
    ) -> bool:
        result = await self.db.execute(
            update(AiToolApproval)
            .where(
                AiToolApproval.id == approval_id,
                AiToolApproval.workflow_run_id == workflow_id,
                AiToolApproval.tenant_id == user_id,
                AiToolApproval.status == "pending",
            )
            .values(status="rejected", approved_by_user_id=user_id, decided_at=decided_at)
            .returning(AiToolApproval.id)
        )
        return result.scalar_one_or_none() is not None

    async def mark_tool_approval_executing(
        self,
        approval_id: str,
        workflow_id: str,
        user_id: str,
        *,
        lease_expires_at=None,
    ) -> bool:
        result = await self.db.execute(
            update(AiToolApproval)
            .where(
                AiToolApproval.id == approval_id,
                AiToolApproval.workflow_run_id == workflow_id,
                AiToolApproval.tenant_id == user_id,
                AiToolApproval.approved_by_user_id == user_id,
                AiToolApproval.status == "approved",
            )
            .values(
                status="executing",
                execution_lease_expires_at=lease_expires_at,
                execution_attempts=AiToolApproval.execution_attempts + 1,
            )
            .returning(AiToolApproval.id)
        )
        return result.scalar_one_or_none() is not None

    async def claim_stale_tool_approval(
        self,
        approval_id: str,
        workflow_id: str,
        user_id: str,
        *,
        now,
        lease_expires_at,
    ) -> bool:
        result = await self.db.execute(
            update(AiToolApproval)
            .where(
                AiToolApproval.id == approval_id,
                AiToolApproval.workflow_run_id == workflow_id,
                AiToolApproval.tenant_id == user_id,
                AiToolApproval.approved_by_user_id == user_id,
                AiToolApproval.status == "executing",
                AiToolApproval.execution_lease_expires_at.is_not(None),
                AiToolApproval.execution_lease_expires_at <= now,
            )
            .values(
                execution_lease_expires_at=lease_expires_at,
                execution_attempts=AiToolApproval.execution_attempts + 1,
            )
            .returning(AiToolApproval.id)
        )
        return result.scalar_one_or_none() is not None

    async def list_stale_executing_approvals(self, *, now, limit: int = 100):
        result = await self.db.execute(
            select(AiToolApproval)
            .where(
                AiToolApproval.status == "executing",
                AiToolApproval.execution_lease_expires_at.is_not(None),
                AiToolApproval.execution_lease_expires_at <= now,
            )
            .order_by(AiToolApproval.execution_lease_expires_at)
            .limit(limit)
        )
        return list(result.scalars().all())

    async def finish_tool_approval(self, approval_id: str, status: str) -> bool:
        if status not in {"completed", "failed", "unknown"}:
            raise ValueError("Invalid terminal approval status")
        result = await self.db.execute(
            update(AiToolApproval)
            .where(
                AiToolApproval.id == approval_id,
                AiToolApproval.status == "executing",
            )
            .values(status=status)
            .returning(AiToolApproval.id)
        )
        return result.scalar_one_or_none() is not None

    async def expire_tool_approval(self, approval_id: str, now) -> bool:
        result = await self.db.execute(
            update(AiToolApproval)
            .where(
                AiToolApproval.id == approval_id,
                AiToolApproval.status == "pending",
                AiToolApproval.expires_at <= now,
            )
            .values(status="expired", decided_at=now)
            .returning(AiToolApproval.id)
        )
        return result.scalar_one_or_none() is not None

    async def create_tool_execution(self, **kwargs) -> AiToolExecution:
        execution = AiToolExecution(**kwargs)
        self.db.add(execution)
        await self.db.flush()
        return execution

    async def update_tool_execution(self, idempotency_key: str, **values) -> bool:
        result = await self.db.execute(
            update(AiToolExecution)
            .where(AiToolExecution.idempotency_key == idempotency_key)
            .values(**values)
            .returning(AiToolExecution.id)
        )
        return result.scalar_one_or_none() is not None

    async def list_tool_executions_for_approval(self, approval_id: str, *, limit: int = 10):
        result = await self.db.execute(
            select(AiToolExecution)
            .where(AiToolExecution.approval_id == approval_id)
            .order_by(AiToolExecution.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_tool_execution_by_key(
        self, idempotency_key: str, *, for_update: bool = False
    ) -> AiToolExecution | None:
        statement = select(AiToolExecution).where(
            AiToolExecution.idempotency_key == idempotency_key
        )
        if for_update:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()

    async def lock_running_run(self, user_id: str, run_id: str) -> AiRun | None:
        return await self.db.scalar(
            select(AiRun)
            .where(AiRun.id == run_id, AiRun.user_id == user_id, AiRun.status == "running")
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def expire_stale_runs(self, cutoff: datetime) -> None:
        await self.db.execute(
            update(AiRun)
            .where(AiRun.status == "running", AiRun.created_at < cutoff)
            .values(
                status="failed",
                error_message="AI execution interrupted",
                completed_at=datetime.now(UTC),
            )
        )

    async def get_run_for_user(self, user_id: str, run_id: str) -> AiRun | None:
        result = await self.db.execute(
            select(AiRun).where(AiRun.user_id == user_id, AiRun.id == run_id)
        )
        return result.scalar_one_or_none()

    async def list_runs_for_user(
        self,
        user_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[AiRun], int]:
        stmt = select(AiRun).where(AiRun.user_id == user_id).order_by(AiRun.created_at.desc())
        return await paginate_scalars(self.db, stmt, limit=limit, offset=offset)

    async def get_agent_run_for_user(self, user_id: str, run_id: str) -> AiRun | None:
        result = await self.db.execute(
            select(AiRun).where(
                AiRun.user_id == user_id,
                AiRun.id == run_id,
                AiRun.agent_id.is_not(None),
            )
        )
        return result.scalar_one_or_none()

    async def list_agent_runs_for_user(
        self,
        user_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[AiRun], int]:
        stmt = (
            select(AiRun)
            .where(AiRun.user_id == user_id, AiRun.agent_id.is_not(None))
            .order_by(AiRun.created_at.desc())
        )
        return await paginate_scalars(self.db, stmt, limit=limit, offset=offset)

    async def list_reviews_for_user(
        self,
        user_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[AiReviewItem], int]:
        stmt = (
            select(AiReviewItem)
            .where(
                (AiReviewItem.requested_by_user_id == user_id)
                | (AiReviewItem.assigned_to_user_id == user_id)
                | (AiReviewItem.reviewed_by_user_id == user_id)
            )
            .order_by(AiReviewItem.updated_at.desc())
        )
        return await paginate_scalars(self.db, stmt, limit=limit, offset=offset)

    async def get_review(self, review_id: str) -> AiReviewItem | None:
        result = await self.db.execute(select(AiReviewItem).where(AiReviewItem.id == review_id))
        return result.scalar_one_or_none()

    async def create_review(self, **kwargs) -> AiReviewItem:
        review = AiReviewItem(**kwargs)
        self.db.add(review)
        await self.db.flush()
        return review

    async def list_feedback_for_run(
        self,
        run_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[AiFeedback], int]:
        stmt = (
            select(AiFeedback)
            .where(AiFeedback.run_id == run_id)
            .order_by(AiFeedback.created_at.desc())
        )
        return await paginate_scalars(self.db, stmt, limit=limit, offset=offset)

    async def create_feedback(self, **kwargs) -> AiFeedback:
        feedback = AiFeedback(**kwargs)
        self.db.add(feedback)
        await self.db.flush()
        return feedback

    async def list_datasets_for_user(
        self,
        user_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[AiEvaluationDataset], int]:
        stmt = (
            select(AiEvaluationDataset)
            .where(AiEvaluationDataset.user_id == user_id)
            .order_by(AiEvaluationDataset.updated_at.desc(), AiEvaluationDataset.id.desc())
        )
        return await paginate_scalars(self.db, stmt, limit=limit, offset=offset)

    async def get_dataset_for_user(
        self, user_id: str, dataset_id: str
    ) -> AiEvaluationDataset | None:
        result = await self.db.execute(
            select(AiEvaluationDataset).where(
                AiEvaluationDataset.user_id == user_id,
                AiEvaluationDataset.id == dataset_id,
            )
        )
        return result.scalar_one_or_none()

    async def create_dataset(self, **kwargs) -> AiEvaluationDataset:
        dataset = AiEvaluationDataset(**kwargs)
        self.db.add(dataset)
        await self.db.flush()
        return dataset

    async def list_dataset_cases(
        self,
        dataset_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[AiEvaluationCase], int]:
        stmt = (
            select(AiEvaluationCase)
            .where(AiEvaluationCase.dataset_id == dataset_id)
            .order_by(AiEvaluationCase.created_at.asc(), AiEvaluationCase.id.asc())
        )
        return await paginate_scalars(self.db, stmt, limit=limit, offset=offset)

    async def count_dataset_cases(self, dataset_id: str) -> int:
        count = await self.db.scalar(
            select(func.count())
            .select_from(AiEvaluationCase)
            .where(AiEvaluationCase.dataset_id == dataset_id)
        )
        return int(count or 0)

    async def list_dataset_cases_keyset(
        self,
        dataset_id: str,
        *,
        limit: int,
        after: tuple[datetime, str] | None = None,
        evaluation_run_id: str | None = None,
        cutoff: datetime | None = None,
    ) -> list[AiEvaluationCase]:
        """Deterministic keyset page ordered by ``(created_at, id)``.

        ``created_at`` alone is not unique, so the primary key breaks ties and
        makes pagination stable even when timestamps collide.
        """
        stmt = select(AiEvaluationCase).where(AiEvaluationCase.dataset_id == dataset_id)
        if cutoff is not None:
            stmt = stmt.where(AiEvaluationCase.created_at <= cutoff)
        if evaluation_run_id is not None:
            stmt = stmt.where(
                ~exists(
                    select(AiEvaluationRunItem.id).where(
                        AiEvaluationRunItem.evaluation_run_id == evaluation_run_id,
                        AiEvaluationRunItem.evaluation_case_id == AiEvaluationCase.id,
                    )
                )
            )
        if after is not None:
            after_created_at, after_id = after
            stmt = stmt.where(
                or_(
                    AiEvaluationCase.created_at > after_created_at,
                    and_(
                        AiEvaluationCase.created_at == after_created_at,
                        AiEvaluationCase.id > after_id,
                    ),
                )
            )
        stmt = stmt.order_by(
            AiEvaluationCase.created_at.asc(),
            AiEvaluationCase.id.asc(),
        ).limit(limit)
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def get_dataset_case(self, case_id: str) -> AiEvaluationCase | None:
        result = await self.db.execute(
            select(AiEvaluationCase).where(AiEvaluationCase.id == case_id)
        )
        return result.scalar_one_or_none()

    async def create_dataset_case(self, **kwargs) -> AiEvaluationCase:
        case = AiEvaluationCase(**kwargs)
        self.db.add(case)
        await self.db.flush()
        return case

    async def create_evaluation_run(self, **kwargs) -> AiEvaluationRun:
        evaluation_run = AiEvaluationRun(**kwargs)
        self.db.add(evaluation_run)
        await self.db.flush()
        return evaluation_run

    async def get_evaluation_run_by_id(self, evaluation_run_id: str) -> AiEvaluationRun | None:
        result = await self.db.execute(
            select(AiEvaluationRun)
            .where(AiEvaluationRun.id == evaluation_run_id)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def claim_evaluation_run(
        self, evaluation_run_id: str, *, owner: str | None = None
    ) -> bool:
        now = datetime.now(UTC)
        result = await self.db.execute(
            update(AiEvaluationRun)
            .where(
                AiEvaluationRun.id == evaluation_run_id,
                AiEvaluationRun.execution_attempts < MAX_EVALUATION_ATTEMPTS,
                or_(
                    AiEvaluationRun.status == "queued",
                    and_(
                        AiEvaluationRun.status == "running", AiEvaluationRun.lease_expires_at < now
                    ),
                ),
            )
            .values(
                status="running",
                execution_owner=owner or str(uuid4()),
                lease_expires_at=now + timedelta(minutes=5),
                execution_attempts=AiEvaluationRun.execution_attempts + 1,
            )
            .returning(AiEvaluationRun.id)
        )
        return result.scalar_one_or_none() is not None

    async def owns_evaluation_run(self, run_id: str, owner: str) -> bool:
        run = await self.db.scalar(
            select(AiEvaluationRun)
            .where(
                AiEvaluationRun.id == run_id,
                AiEvaluationRun.execution_owner == owner,
                AiEvaluationRun.status == "running",
                AiEvaluationRun.lease_expires_at > datetime.now(UTC),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if run is None:
            return False
        run.lease_expires_at = datetime.now(UTC) + timedelta(minutes=5)
        return True

    async def mark_evaluation_run_failed(self, evaluation_run_id: str) -> None:
        await self.db.execute(
            update(AiEvaluationRun)
            .where(
                AiEvaluationRun.id == evaluation_run_id,
                AiEvaluationRun.status.in_(("queued", "running")),
            )
            .values(status="failed", completed_at=datetime.now(UTC))
        )

    async def create_evaluation_run_item(self, **kwargs) -> AiEvaluationRunItem:
        item = AiEvaluationRunItem(**kwargs)
        self.db.add(item)
        await self.db.flush()
        await self._account_for_evaluation_items([item])
        return item

    async def create_evaluation_run_items_batch(self, items: list[dict]) -> list[str]:
        if not items:
            return []
        # A failed attempt may have stopped before its allocated AI run was committed.
        uncertain = {
            item["ai_run_id"]
            for item in items
            if item.get("execution_issue") and item.get("ai_run_id")
        }
        existing = (
            set(await self.db.scalars(select(AiRun.id).where(AiRun.id.in_(uncertain))))
            if uncertain
            else set()
        )
        missing = uncertain - existing
        rows = [
            {
                **item,
                "execution_issue": item.get("execution_issue"),
                "ai_run_id": None if item.get("ai_run_id") in missing else item.get("ai_run_id"),
            }
            for item in items
        ]
        statement = (
            insert(AiEvaluationRunItem)
            .values(rows)
            .on_conflict_do_nothing(constraint="uq_ai_evaluation_run_item_case")
            .returning(AiEvaluationRunItem)
        )
        inserted = list(await self.db.scalars(statement))
        await self._account_for_evaluation_items(inserted)
        return [item.id for item in inserted]

    async def _account_for_evaluation_items(self, rows: list[AiEvaluationRunItem]) -> None:
        """Update progress in the same transaction, counting only newly inserted outcomes."""
        by_run = defaultdict(list)
        for row in rows:
            by_run[row.evaluation_run_id].append(row)
        for run_id, added in by_run.items():
            run = AiEvaluationRun
            attempted = run.attempted_cases + len(added)
            await self.db.execute(
                update(run)
                .where(run.id == run_id)
                .values(
                    attempted_cases=attempted,
                    passed_cases=run.passed_cases + sum(row.passed for row in added),
                    errored_cases=run.errored_cases
                    + sum(row.execution_issue == "errored" for row in added),
                    cancelled_cases=run.cancelled_cases
                    + sum(row.execution_issue == "cancelled" for row in added),
                    average_score=(
                        run.average_score * run.attempted_cases + sum(row.score for row in added)
                    )
                    / attempted,
                )
            )

    async def list_evaluation_runs_for_user(
        self,
        user_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[AiEvaluationRun], int]:
        stmt = (
            select(AiEvaluationRun)
            .where(AiEvaluationRun.user_id == user_id)
            .order_by(AiEvaluationRun.created_at.desc(), AiEvaluationRun.id.desc())
        )
        return await paginate_scalars(self.db, stmt, limit=limit, offset=offset)
