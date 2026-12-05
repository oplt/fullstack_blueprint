from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.domain import MemoryItem, MemorySearchRequest
from backend.modules.memory.retrieval import MemoryContextBuilder, included_memory_items
from backend.modules.memory.service import MemoryService
from backend.modules.rag.config import RagConfig
from backend.modules.rag.context import (
    RagContextBuilder,
    render_reference_data,
)
from backend.modules.rag.domain import RetrievalOutcome, RetrievalRequest, RetrievedChunk
from backend.modules.rag.retrieval import RetrievalService

logger = logging.getLogger(__name__)
PROMPT_MEMORY_RESULT_FIELDS = 3


@dataclass(frozen=True, slots=True)
class PromptContextOutcome:
    system_context: str | None
    document_context: str
    memory_context: str
    chunks: list[RetrievedChunk] = field(default_factory=list)
    retrieved_memories: list[MemoryItem] = field(default_factory=list)
    retrieval_degraded: bool = False
    memory_degraded: bool = False
    degradation_reason: str | None = None
    no_matches: bool = False
    injection_chunks_filtered: int = 0

    @property
    def retrieved_chunk_ids(self) -> list[str]:
        return [chunk.chunk_id for chunk in self.chunks]


class PromptContextService:
    """Composes bounded RAG and memory context for every generation entry point."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        rag_config: RagConfig | None = None,
        memory: MemoryService | None = None,
        memory_config: MemoryConfig | None = None,
    ) -> None:
        bind = db.bind if isinstance(db, AsyncSession) else None
        self._sessions = (
            async_sessionmaker(bind, expire_on_commit=False)
            if isinstance(bind, AsyncEngine)
            else None
        )
        self._owns_memory = memory is None
        self.rag_config = rag_config or RagConfig.from_settings()
        self.memory_config = memory_config or MemoryConfig.from_settings()
        self.retrieval = RetrievalService(db, self.rag_config)
        self.memory = memory or MemoryService(db)
        self.context_builder = RagContextBuilder()

    async def build(
        self,
        *,
        query: str,
        user_id: str,
        agent_id: str,
        run_id: str | None,
        project_id: str | None,
        document_ids: list[str] | None,
        top_k: int | None,
        include_memory: bool = True,
        include_retrieval: bool = True,
        organization_id: str | None = None,
    ) -> PromptContextOutcome:
        if self._sessions is not None and self._owns_memory:
            retrieval_result, memory_result = await asyncio.gather(
                self._retrieve(
                    query=query,
                    user_id=user_id,
                    project_id=project_id,
                    document_ids=document_ids,
                    top_k=top_k,
                    include_retrieval=include_retrieval,
                    organization_id=organization_id,
                ),
                self._recall_memory(
                    query=query,
                    user_id=user_id,
                    agent_id=agent_id,
                    run_id=run_id,
                    project_id=project_id,
                    include_memory=include_memory,
                ),
                return_exceptions=True,
            )
        else:
            # Injected services can share the caller's AsyncSession. Run serially
            # and preserve independent degradation instead of concurrent DB use.
            try:
                retrieval_result = await self._retrieve(
                    query=query,
                    user_id=user_id,
                    project_id=project_id,
                    document_ids=document_ids,
                    top_k=top_k,
                    include_retrieval=include_retrieval,
                    organization_id=organization_id,
                )
            except Exception as exc:
                retrieval_result = exc
            try:
                memory_result = await self._recall_memory(
                    query=query,
                    user_id=user_id,
                    agent_id=agent_id,
                    run_id=run_id,
                    project_id=project_id,
                    include_memory=include_memory,
                )
            except Exception as exc:
                memory_result = exc

        retrieval = self._normalize_retrieval(retrieval_result, user_id=user_id)
        memory_context, memories, memory_degraded = self._normalize_memory(
            memory_result,
            user_id=user_id,
            run_id=run_id,
        )
        # Reserve room for the retrieval query and share one evidence budget across
        # remembered and document content. Count UTF-8 bytes when no generation
        # model is known; this bounds CJK and escaped JSON safely.
        query_bytes = len(query.encode("utf-8"))
        evidence_budget = max(0, self.rag_config.max_context_tokens - query_bytes - 512)
        memory_budget = min(self.memory_config.context_token_budget, evidence_budget)
        selection = MemoryContextBuilder(
            self.memory, config=self.memory_config
        ).select_context_block(
            memories,
            token_budget=memory_budget,
            token_counter=lambda value: len(
                render_reference_data("untrusted_memory", value).encode("utf-8")
            ),
        )
        memory_context = selection.text
        memories = included_memory_items(memories, selection.included_ids)
        wrapped_memory = (
            render_reference_data("untrusted_memory", memory_context) if memory_context else ""
        )
        document_budget = max(
            0, self.rag_config.max_context_tokens - query_bytes - len(wrapped_memory.encode()) - 2
        )
        bounded_chunks = self.context_builder.select_context_for_generation(
            retrieval.chunks,
            max_tokens=document_budget,
            reserved_tokens=512,
            overlap_dedupe_threshold=getattr(
                self.rag_config, "context_overlap_dedupe_threshold", 0.8
            ),
            ordering_policy=getattr(self.rag_config, "context_ordering_policy", "relevance"),
            token_counter=lambda value: len(value.encode("utf-8")),
        ).chunks
        document_context = self.context_builder.build_document_context_block(bounded_chunks)
        system_context = self.context_builder.assemble_agent_system_context(
            memory_context=wrapped_memory or None,
            document_context=document_context or None,
        )
        reason = retrieval.degradation_reason
        if memory_degraded and not reason:
            reason = "memory_recall_failed"
        return PromptContextOutcome(
            system_context=system_context,
            document_context=document_context,
            memory_context=memory_context,
            chunks=bounded_chunks,
            retrieved_memories=memories,
            retrieval_degraded=retrieval.degraded,
            memory_degraded=memory_degraded,
            degradation_reason=reason,
            no_matches=retrieval.no_matches,
            injection_chunks_filtered=retrieval.injection_chunks_filtered,
        )

    async def _retrieve(
        self,
        *,
        query: str,
        user_id: str,
        project_id: str | None,
        document_ids: list[str] | None,
        top_k: int | None,
        include_retrieval: bool = True,
        organization_id: str | None = None,
    ) -> RetrievalOutcome:
        if not include_retrieval or not self.rag_config.enabled or not query:
            return RetrievalOutcome(chunks=[])
        filters: dict = {
            "owner_scoped": True,
            "organization_scoped": True,
            "organization_id": organization_id,
        }
        if document_ids is not None:
            filters["document_ids"] = document_ids
        request = RetrievalRequest(
            query=query,
            user_id=user_id,
            project_id=project_id,
            top_k=top_k,
            filters=filters,
            organization_id=organization_id,
            organization_scoped=True,
        )
        if self._sessions is not None:
            async with self._sessions() as db:
                outcome = await RetrievalService(db, self.rag_config).retrieve(request)
                await db.commit()
                return outcome
        return await self.retrieval.retrieve(request)

    async def _recall_memory(
        self,
        *,
        query: str,
        user_id: str,
        agent_id: str,
        run_id: str | None,
        project_id: str | None,
        include_memory: bool,
    ) -> tuple[str, list[MemoryItem], bool]:
        if not include_memory or not self.memory_config.enabled or not query:
            return "", [], False
        request = MemorySearchRequest(
            user_id=user_id, agent_id=agent_id, query=query, run_id=run_id, project_id=project_id
        )
        if self._sessions is not None and self._owns_memory:
            async with self._sessions() as db:
                result = await MemoryService(db).recall_for_prompt(request, audit_commit=True)
                await db.commit()
                return result
        return await self.memory.recall_for_prompt(request, audit_commit=False)

    @staticmethod
    def _normalize_retrieval(result: object, *, user_id: str) -> RetrievalOutcome:
        if isinstance(result, BaseException):
            logger.error("Prompt retrieval degraded user=%s: %s", user_id, type(result).__name__)
            return RetrievalOutcome(
                chunks=[],
                degraded=True,
                degradation_reason="retrieval_failed",
            )
        if isinstance(result, RetrievalOutcome):
            return result
        return RetrievalOutcome(
            chunks=[],
            degraded=True,
            degradation_reason="retrieval_invalid_result",
        )

    @staticmethod
    def _normalize_memory(
        result: object,
        *,
        user_id: str,
        run_id: str | None,
    ) -> tuple[str, list[MemoryItem], bool]:
        if isinstance(result, BaseException):
            logger.error(
                "Prompt memory degraded user=%s run=%s: %s", user_id, run_id, type(result).__name__
            )
            return "", [], True
        if isinstance(result, tuple) and len(result) == PROMPT_MEMORY_RESULT_FIELDS:
            context, memories, degraded = result
            return str(context), list(memories), bool(degraded)
        return "", [], True
