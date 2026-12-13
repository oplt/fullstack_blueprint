from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from time import perf_counter
from types import SimpleNamespace
from typing import Any, NotRequired, TypedDict, Unpack

from fastapi import HTTPException

from backend.core.config import settings
from backend.core.pagination import DEFAULT_PAGE_LIMIT
from backend.core.processing_policy import current_policy
from backend.core.prompt_context import RAG_UNTRUSTED_CONTEXT_RULE, render_reference_data
from backend.modules.ai import metrics
from backend.modules.ai.contracts import AiMessage, AiMessageRole, AiProviderRequest
from backend.modules.ai.document_service import RetrievalCapability, configured_retrieval
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.ai.models import AiPromptTemplate, AiPromptVersion, AiRun
from backend.modules.ai.prompts import AiPromptService, _render_template
from backend.modules.ai.service import AiBaseService
from backend.modules.identity.public import Principal


@dataclass(frozen=True, slots=True)
class ResolvedPrompt:
    """Execution settings captured from a version and its owner-checked template."""

    user_id: str
    template_id: str
    version_id: str
    provider_key: str
    model_name: str
    response_format: str
    system_prompt: str
    user_prompt_template: str
    temperature: float
    input_cost_per_million: int
    output_cost_per_million: int

    @classmethod
    def from_version(cls, template: AiPromptTemplate, version: AiPromptVersion) -> ResolvedPrompt:
        return cls(
            user_id=template.user_id,
            template_id=template.id,
            version_id=version.id,
            provider_key=version.provider_key,
            model_name=version.model_name,
            response_format=version.response_format,
            system_prompt=version.system_prompt,
            user_prompt_template=version.user_prompt_template,
            temperature=version.temperature,
            input_cost_per_million=version.input_cost_per_million,
            output_cost_per_million=version.output_cost_per_million,
        )


class _PromptRunOptions(TypedDict):
    variables: dict[str, Any]
    retrieval_query: str | None
    document_ids: list[str]
    top_k: int
    review_required: bool
    evaluation_dataset_id: NotRequired[str | None]
    evaluation_case_id: NotRequired[str | None]
    additional_system_context: NotRequired[str | None]
    retrieved_chunk_ids: NotRequired[list[str] | None]
    retrieval_degraded: NotRequired[bool]
    memory_degraded: NotRequired[bool]
    degradation_reason: NotRequired[str | None]
    injection_chunks_filtered: NotRequired[int]
    agent_id: NotRequired[str | None]
    agent_run_id: NotRequired[str | None]
    origin: NotRequired[str]
    run_id: NotRequired[str | None]
    tenant_id: NotRequired[str | None]
    commit: NotRequired[bool]


class AiRunService(AiBaseService):
    def __init__(
        self,
        db,
        *,
        retrieval_factory=configured_retrieval,
    ):
        super().__init__(db)
        self.retrieval_factory = retrieval_factory

    def retrieval_capability(self) -> RetrievalCapability:
        return self.retrieval_factory(self.db)

    async def _resolve_prompt_version(
        self,
        user: Principal,
        *,
        prompt_template_key: str | None,
        prompt_version_id: str | None,
    ) -> ResolvedPrompt:
        template, version = await AiPromptService(self.db)._resolve_prompt_version(
            user, prompt_template_key=prompt_template_key, prompt_version_id=prompt_version_id
        )
        return ResolvedPrompt.from_version(template, version)

    async def run_prompt(
        self,
        user: Principal,
        *,
        prompt_template_key: str | None,
        prompt_version_id: str | None,
        **options: Unpack[_PromptRunOptions],
    ) -> AiRun:
        prompt = await self._resolve_prompt_version(
            user,
            prompt_template_key=prompt_template_key,
            prompt_version_id=prompt_version_id,
        )
        return await self.run_resolved_prompt(prompt, **options)

    async def run_resolved_prompt(
        self,
        prompt: ResolvedPrompt,
        *,
        variables: dict[str, Any],
        retrieval_query: str | None,
        document_ids: list[str],
        top_k: int,
        review_required: bool,
        evaluation_dataset_id: str | None = None,
        evaluation_case_id: str | None = None,
        additional_system_context: str | None = None,
        retrieved_chunk_ids: list[str] | None = None,
        retrieval_degraded: bool = False,
        memory_degraded: bool = False,
        degradation_reason: str | None = None,
        injection_chunks_filtered: int = 0,
        agent_id: str | None = None,
        agent_run_id: str | None = None,
        origin: str = "application",
        commit: bool = True,
        run_id: str | None = None,
        tenant_id: str | None = None,
    ) -> AiRun:
        resolved_chunk_ids = list(retrieved_chunk_ids or [])
        if retrieval_query and settings.RAG_ENABLED:
            if commit:
                await self.db.commit()
            context = await self.retrieval_capability().build(
                query=retrieval_query,
                user_id=prompt.user_id,
                agent_id="default",
                run_id=None,
                project_id=None,
                document_ids=document_ids or None,
                top_k=top_k,
            )
            resolved_chunk_ids = context.retrieved_chunk_ids
            retrieval_degraded = context.retrieval_degraded
            memory_degraded = context.memory_degraded
            degradation_reason = context.degradation_reason
            injection_chunks_filtered = context.injection_chunks_filtered
            additional_system_context = self._merge_system_context(
                additional_system_context,
                context.system_context,
            )

        variables = dict(variables)
        supplied_context = variables.pop("retrieval_context", None)
        if isinstance(supplied_context, str) and supplied_context:
            additional_system_context = self._merge_system_context(
                additional_system_context,
                render_reference_data("untrusted_reference", supplied_context),
            )
        template_variables = {**variables, "retrieval_context": ""}
        rendered_system_prompt = _render_template(prompt.system_prompt, template_variables)
        stored_user_prompt = _render_template(prompt.user_prompt_template, template_variables)
        rendered_user_prompt = stored_user_prompt
        if additional_system_context:
            rendered_system_prompt = (
                f"{rendered_system_prompt.rstrip()}\n\n{RAG_UNTRUSTED_CONTEXT_RULE}"
            )
            rendered_user_prompt = f"{stored_user_prompt}\n\n{additional_system_context}"
        run = await self.repo.create_run(
            id=run_id,
            user_id=prompt.user_id,
            prompt_template_id=prompt.template_id,
            prompt_version_id=prompt.version_id,
            evaluation_dataset_id=evaluation_dataset_id,
            evaluation_case_id=evaluation_case_id,
            agent_id=agent_id,
            agent_run_id=agent_run_id,
            origin=origin,
            provider_key=prompt.provider_key,
            model_name=prompt.model_name,
            status="running",
            response_format=prompt.response_format,
            variables_json=variables,
            retrieval_query=retrieval_query,
            retrieved_chunk_ids_json=resolved_chunk_ids,
            retrieval_degraded=retrieval_degraded,
            memory_degraded=memory_degraded,
            degradation_reason=degradation_reason,
            injection_chunks_filtered=injection_chunks_filtered,
            input_messages_json=[
                {"role": "system", "content": rendered_system_prompt},
                {"role": "user", "content": stored_user_prompt},
            ],
            tenant_id=tenant_id or prompt.user_id,
            data_region=None,
            input_hash=sha256(stored_user_prompt.encode()).hexdigest(),
            routing_policy_json={"source": "prompt_version", "deterministic": True},
            review_status="pending" if review_required else "not_requested",
        )

        await self.db.flush()
        return await self._finalize_run_generation(
            run=run,
            version=prompt,
            rendered_system_prompt=rendered_system_prompt,
            rendered_user_prompt=rendered_user_prompt,
            review_required=review_required,
            commit=commit,
        )

    @staticmethod
    def _merge_system_context(*blocks: str | None) -> str | None:
        merged = [block.strip() for block in blocks if block and block.strip()]
        return "\n\n".join(merged) or None

    async def _finalize_run_generation(
        self,
        *,
        run: AiRun,
        version: ResolvedPrompt | SimpleNamespace,
        rendered_system_prompt: str,
        rendered_user_prompt: str,
        review_required: bool,
        commit: bool,
        output_capture: list[str | None] | None = None,
    ) -> AiRun:
        started = perf_counter()
        run_id, user_id = run.id, run.user_id
        provider_completed = False
        if commit:
            # Persist the initial "running" state and release the checked-out
            # database connection before the external provider call so a slow
            # LLM response never holds a transaction or pool connection open.
            await self.db.commit()
        try:
            result = await self.gateway.generate(
                AiProviderRequest(
                    model=version.model_name,
                    messages=[
                        AiMessage(role=AiMessageRole.SYSTEM, content=rendered_system_prompt),
                        AiMessage(role=AiMessageRole.USER, content=rendered_user_prompt),
                    ],
                    response_format=version.response_format,
                    temperature=version.temperature,
                    max_output_tokens=getattr(version, "max_output_tokens", None),
                    metadata={
                        "provider_key": run.provider_key,
                        "run_id": run.id,
                        "tenant_id": getattr(run, "tenant_id", None) or run.user_id,
                        "owner_user_id": run.user_id,
                        "origin": getattr(run, "origin", "application"),
                        "prompt_version_id": getattr(run, "prompt_version_id", None) or "",
                        "processing_policy": current_policy().value,
                    },
                )
            )
            provider_completed = True
            if commit:
                persisted = await self.repo.lock_running_run(user_id, run_id)
                if persisted is None:
                    raise HTTPException(status_code=409, detail="AI run already finalized")
                run = persisted
            latency_ms = int((perf_counter() - started) * 1000)
            metrics.ai_run_latency_ms.observe(latency_ms)
            run.status = "completed"
            if output_capture is not None:
                output_capture.append(result.output_text)
            else:
                run.output_text = result.output_text
                run.output_json = result.output_json
            run.latency_ms = latency_ms
            run.input_tokens = result.usage.input_tokens
            run.output_tokens = result.usage.output_tokens
            run.total_tokens = result.usage.total_tokens
            run.provider_request_id = result.provider_request_id
            run.estimated_cost_micros = round(
                (
                    result.usage.input_tokens * version.input_cost_per_million
                    + result.usage.output_tokens * version.output_cost_per_million
                )
                / 1_000_000
            )
            metrics.ai_cost_micros_total.inc(run.estimated_cost_micros)
            run.completed_at = datetime.now(UTC)
            await self.repo.create_usage_record(
                run_id=run.id,
                user_id=run.user_id,
                tenant_id=getattr(run, "tenant_id", None) or run.user_id,
                provider_key=run.provider_key,
                model_name=run.model_name,
                input_tokens=result.usage.input_tokens,
                output_tokens=result.usage.output_tokens,
                cost_micros=run.estimated_cost_micros,
            )
            if review_required:
                await self.repo.create_review(
                    run_id=run.id,
                    requested_by_user_id=run.user_id,
                    status="pending",
                )

            if commit:
                await self.db.commit()
        except asyncio.CancelledError:
            metrics.ai_run_failed_total.inc()
            if commit:
                await self.db.rollback()
                persisted = await self.repo.lock_running_run(user_id, run_id)
                if persisted is None or persisted.status != "running":
                    raise
                run = persisted
            run.status = "cancelled"
            run.error_message = "AI generation cancelled"
            run.completed_at = datetime.now(UTC)
            if commit:
                await self.db.commit()
            raise
        except AiProviderError as exc:
            metrics.ai_run_failed_total.inc()
            if commit:
                await self.db.rollback()
                persisted = await self.repo.lock_running_run(user_id, run_id)
                if persisted is None or persisted.status != "running":
                    raise
                run = persisted
            run.status = "cancelled" if exc.kind == AiErrorKind.CANCELLED else "failed"
            run.error_message = str(exc)
            run.provider_request_id = exc.provider_request_id
            run.retry_count = exc.attempt
            run.completed_at = datetime.now(UTC)
            if commit:
                await self.db.commit()
            status_code = {
                AiErrorKind.CONFIGURATION: 422,
                AiErrorKind.AUTHENTICATION: 502,
                AiErrorKind.INVALID_REQUEST: 422,
                AiErrorKind.STRUCTURED_OUTPUT: 502,
                AiErrorKind.RATE_LIMIT: 429,
                AiErrorKind.TIMEOUT: 504,
                AiErrorKind.CANCELLED: 499,
                AiErrorKind.CIRCUIT_OPEN: 503,
                AiErrorKind.BUDGET_EXCEEDED: 429,
            }.get(exc.kind, 502)
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
        except HTTPException as exc:
            metrics.ai_run_failed_total.inc()
            if commit:
                await self.db.rollback()
                persisted = await self.repo.lock_running_run(user_id, run_id)
                if persisted is None or persisted.status != "running":
                    raise
                run = persisted
            run.status = "failed"
            run.error_message = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
            run.completed_at = datetime.now(UTC)
            if commit:
                await self.db.commit()
            raise
        except Exception as exc:
            metrics.ai_run_failed_total.inc()
            message = (
                "AI result persistence failed"
                if provider_completed
                else "AI provider execution failed"
            )
            if commit:
                await self.db.rollback()
                persisted = await self.repo.lock_running_run(user_id, run_id)
                if persisted is None or persisted.status != "running":
                    raise
                run = persisted
            run.status = "failed"
            run.error_message = message
            run.completed_at = datetime.now(UTC)
            if commit:
                await self.db.commit()
            raise HTTPException(
                status_code=500 if provider_completed else 502, detail=message
            ) from exc

        return run

    async def list_runs(
        self,
        user: Principal,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ):
        return await self.repo.list_runs_for_user(user.id, limit=limit, offset=offset)
