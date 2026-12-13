from __future__ import annotations

import logging
from time import perf_counter
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.agents.context import AgentPromptContextBuilder
from backend.modules.ai import metrics
from backend.modules.ai.runs import AiRunService
from backend.modules.identity.public import Principal
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.domain import WorkingMemoryContext
from backend.modules.memory.jobs import queue_turn_memory_extraction
from backend.modules.memory.service import MemoryService
from backend.modules.memory.sources import content_revision

logger = logging.getLogger(__name__)

DEFAULT_AGENT_ID = "default"


class AgentService:
    """
    Orchestrates authenticated AI agent runs with layered memory and RAG context.

    User identity always comes from the authenticated User object — never from message text.
    """

    def __init__(self, db: AsyncSession):
        self.db = db
        self.ai = AiRunService(db)
        self.memory = MemoryService(db)
        self.config = MemoryConfig.from_settings()
        self.prompt_context = AgentPromptContextBuilder(db, self.memory)

    async def run_agent_prompt(
        self,
        user: Principal,
        *,
        prompt_template_key: str | None,
        prompt_version_id: str | None,
        variables: dict[str, Any],
        retrieval_query: str | None,
        document_ids: list[str],
        top_k: int,
        review_required: bool,
        agent_id: str = DEFAULT_AGENT_ID,
        run_id: str | None = None,
        project_id: str | None = None,
        user_message: str | None = None,
        organization_id: str | None = None,
    ):
        started = perf_counter()
        resolved_run_id = run_id or str(uuid4())
        canonical_user_message = (
            user_message
            if isinstance(user_message, str) and user_message.strip()
            else (
                variables.get("user_message")
                if isinstance(variables.get("user_message"), str)
                and str(variables.get("user_message")).strip()
                else None
            )
        )
        working = WorkingMemoryContext(
            user_message=canonical_user_message or "",
            run_id=resolved_run_id,
            project_id=project_id,
        )

        query = retrieval_query or canonical_user_message or ""
        prompt_context = await self.prompt_context.build(
            user_id=user.id,
            agent_id=agent_id,
            query=query,
            run_id=resolved_run_id,
            project_id=project_id,
            retrieval_query=retrieval_query,
            document_ids=document_ids,
            top_k=top_k,
        )
        working.retrieved_memories = prompt_context.retrieved_memories

        run_variables = dict(variables)
        if working.user_message:
            # Persist the user-authored turn on the run so workers never infer
            # provenance from rendered templates or injected context.
            run_variables["user_message"] = working.user_message
            run_variables["canonical_user_message"] = working.user_message
        run = await self.ai.run_prompt(
            user,
            prompt_template_key=prompt_template_key,
            prompt_version_id=prompt_version_id,
            variables=run_variables,
            retrieval_query=prompt_context.effective_retrieval_query,
            document_ids=document_ids,
            top_k=top_k,
            review_required=review_required,
            additional_system_context=prompt_context.additional_system_context,
            retrieved_chunk_ids=prompt_context.retrieved_chunk_ids,
            retrieval_degraded=prompt_context.retrieval_degraded,
            memory_degraded=prompt_context.memory_degraded,
            degradation_reason=prompt_context.degradation_reason,
            injection_chunks_filtered=prompt_context.injection_chunks_filtered,
            agent_id=agent_id,
            agent_run_id=resolved_run_id,
            tenant_id=organization_id,
        )

        if prompt_context.retrieval_degraded:
            metrics.agent_context_degraded_total.labels(source="retrieval").inc()
        if prompt_context.memory_degraded:
            metrics.agent_context_degraded_total.labels(source="memory").inc()

        if (
            self.config.enabled
            and self.config.write_enabled
            and self.config.mem0_configured
            and run.status == "completed"
            and run.output_text
        ):
            durable_user_message = (run.variables_json or {}).get("canonical_user_message")
            if not isinstance(durable_user_message, str):
                durable_user_message = (run.variables_json or {}).get("user_message")
            source_revision = (
                content_revision(durable_user_message)
                if isinstance(durable_user_message, str) and durable_user_message.strip()
                else None
            )
            if source_revision is None:
                logger.info(
                    "Memory extraction skipped: run has no durable user input run=%s",
                    resolved_run_id,
                )
            else:
                try:
                    await queue_turn_memory_extraction(
                        user_id=user.id,
                        agent_id=agent_id,
                        run_id=resolved_run_id,
                        project_id=project_id,
                        source_message_id=run.id,
                        source_revision=source_revision,
                        organization_id=organization_id,
                    )
                except Exception:
                    logger.exception(
                        "Memory extraction queue degraded for user=%s run=%s",
                        user.id,
                        resolved_run_id,
                    )

        metrics.agent_run_latency_ms.observe((perf_counter() - started) * 1000)
        return run, resolved_run_id, working

    async def list_runs(self, user: Principal, *, limit: int, offset: int):
        return await self.ai.repo.list_agent_runs_for_user(user.id, limit=limit, offset=offset)

    async def get_run(self, user: Principal, run_id: str):
        run = await self.ai.repo.get_agent_run_for_user(user.id, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Agent run not found")
        return run
