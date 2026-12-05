"""RAG retrieval as a first-class, module-owned assistant tool."""

from __future__ import annotations

import logging

from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.core.config import settings
from backend.core.db.session import SessionLocal
from backend.modules.agents.contracts import (
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolSideEffect,
    TypedToolRegistry,
)
from backend.modules.rag.config import RagConfig
from backend.modules.rag.domain import RetrievalRequest, RetrievedChunk

logger = logging.getLogger(__name__)

_MAX_CHUNK_CHARS = 1_200
_MAX_EVIDENCE_CHARS = 8_000


class KnowledgeSearchInput(BaseModel):
    query: str = Field(min_length=2, max_length=4_000)
    project_id: str | None = Field(default=None, max_length=64)
    document_ids: list[str] = Field(default_factory=list, max_length=20)
    top_k: int = Field(default=8, ge=1, le=20)


class KnowledgeChunk(BaseModel):
    chunk_id: str
    document_id: str
    filename: str
    content: str
    score: float
    page_number: int | None = None
    chunk_index: int
    index_revision_id: str | None = None


class KnowledgeSearchOutput(BaseModel):
    chunks: list[KnowledgeChunk] = Field(default_factory=list)
    sources: list[dict] = Field(default_factory=list)
    degraded: bool = False
    no_matches: bool = False
    reason: str | None = None


def _source_list(chunks: list[KnowledgeChunk]) -> list[dict]:
    return [
        {
            "id": chunk.chunk_id,
            "title": chunk.filename,
            "snippet": chunk.content[:240],
            "sourceType": "document",
            "documentId": chunk.document_id,
            "pageNumber": chunk.page_number,
            "indexRevisionId": chunk.index_revision_id,
        }
        for chunk in chunks
    ]


def _bounded_chunks(chunks: list[RetrievedChunk]) -> list[KnowledgeChunk]:
    bounded: list[KnowledgeChunk] = []
    remaining = _MAX_EVIDENCE_CHARS
    for chunk in chunks:
        if remaining <= 0:
            break
        content = chunk.content[: min(_MAX_CHUNK_CHARS, remaining)]
        remaining -= len(content)
        bounded.append(
            KnowledgeChunk(
                chunk_id=chunk.chunk_id,
                document_id=chunk.document_id,
                filename=chunk.filename,
                content=content,
                score=chunk.score,
                page_number=chunk.page_number,
                chunk_index=chunk.chunk_index,
                index_revision_id=chunk.index_revision_id,
            )
        )
    return bounded


async def _allowed_document_ids(
    db, context: ToolExecutionContext, requested: set[str] | None = None
) -> set[str]:
    """Return authorized IDs among the requested set, never the whole workspace.

    Unrestricted search passes its ACL to retrieval as SQL predicates instead of
    materializing every document id. Explicit selections validate only the small
    requested set in one query.
    """

    from backend.modules.rag.models import RagDocument  # noqa: PLC0415

    if requested is not None and not requested:
        return set()
    statement = select(RagDocument.id).where(
        RagDocument.user_id == context.user_id,
        RagDocument.deleted_at.is_(None),
        RagDocument.organization_id.is_(None)
        if context.organization_id is None
        else RagDocument.organization_id == context.organization_id,
    )
    if requested is not None:
        statement = statement.where(RagDocument.id.in_(requested))
    return set((await db.scalars(statement)).all())


async def knowledge_search(  # noqa: C901
    payload: KnowledgeSearchInput, context: ToolExecutionContext
):
    """Retrieve owner-scoped evidence; never synthesize document content."""

    config = RagConfig.from_settings()
    if not config.enabled:
        raise ToolExecutionDenied("Document retrieval is disabled")

    from backend.modules.projects.service import ProjectsService  # noqa: PLC0415 - optional module
    from backend.modules.rag.service import RagPipelineService  # noqa: PLC0415 - optional capability

    if context.project_id and payload.project_id not in {None, context.project_id}:
        raise ToolExecutionDenied("Search project is outside the selected scope")
    project_id = context.project_id or payload.project_id
    if context.organization_id and project_id:
        raise ToolExecutionDenied("Projects are personal-only in organization scope")

    async with SessionLocal() as db:
        document_ids = list(payload.document_ids) or None
        if context.document_ids is not None:
            context_docs = set(context.document_ids)
            if document_ids and not set(document_ids).issubset(context_docs):
                raise ToolExecutionDenied("Search documents are outside the selected scope")
            document_ids = document_ids if document_ids is not None else sorted(context_docs)
        filters: dict = {
            "owner_scoped": True,
            "organization_scoped": True,
            "organization_id": context.organization_id,
        }
        if document_ids is not None:
            if not document_ids:
                return KnowledgeSearchOutput(no_matches=True)
            requested = set(document_ids)
            if await _allowed_document_ids(db, context, requested) != requested:
                raise ToolExecutionDenied("Search documents are outside the selected scope")
            filters["document_ids"] = sorted(requested)
        if project_id:
            try:
                await ProjectsService(db).get_project(context.user_id, project_id)
            except Exception as exc:  # HTTPException or not found
                raise ToolExecutionDenied("Project access denied") from exc
        try:
            outcome = await RagPipelineService(db, config).retrieval.retrieve(
                RetrievalRequest(
                    query=payload.query,
                    user_id=context.user_id,
                    project_id=project_id,
                    top_k=payload.top_k,
                    filters=filters,
                    organization_id=context.organization_id,
                    organization_scoped=True,
                )
            )
        except Exception:
            logger.exception("rag.search failed for user=%s", context.user_id)
            return KnowledgeSearchOutput(
                chunks=[],
                sources=[],
                degraded=True,
                no_matches=False,
                reason="retrieval_failed",
            )
        bounded = _bounded_chunks(outcome.chunks)
        return KnowledgeSearchOutput(
            chunks=bounded,
            sources=_source_list(bounded),
            degraded=outcome.degraded,
            no_matches=not outcome.degraded and (outcome.no_matches or not outcome.chunks),
            reason=outcome.degradation_reason,
        )


def register_rag_tools(registry: TypedToolRegistry) -> None:
    if not settings.RAG_ENABLED:
        return
    registry.register(
        ToolDefinition(
            identifier="rag.search",
            version=1,
            description=(
                "Search authorized uploaded documents and transcripts. Returns bounded evidence "
                "with document provenance. Use when the answer depends on organization knowledge."
            ),
            required_permissions=frozenset({"ai.tool.read"}),
            side_effect=ToolSideEffect.READ_ONLY,
        ),
        input_model=KnowledgeSearchInput,
        output_model=KnowledgeSearchOutput,
        handler=knowledge_search,
    )


# Backwards-compatible helper retained for evaluation and direct callers.
async def rag_search_tool(
    db,
    *,
    query: str,
    user_id: str,
    project_id: str | None = None,
    top_k: int | None = None,
    document_ids: list[str] | None = None,
) -> tuple[list[RetrievedChunk], str]:
    from backend.modules.rag.context import RagContextBuilder  # noqa: PLC0415
    from backend.modules.rag.service import RagPipelineService  # noqa: PLC0415

    config = RagConfig.from_settings()
    if not config.enabled:
        return [], ""

    pipeline = RagPipelineService(db, config)
    filters = None
    if document_ids is not None:
        filters = {"document_ids": document_ids, "owner_scoped": True}
    try:
        outcome = await pipeline.retrieval.retrieve(
            RetrievalRequest(
                query=query,
                user_id=user_id,
                project_id=project_id,
                top_k=top_k,
                filters=filters,
            )
        )
        chunks = outcome.chunks
    except Exception:
        logger.exception("rag_search_tool failed for user=%s", user_id)
        return [], ""

    builder = RagContextBuilder()
    bounded = builder.trim_chunks_to_token_budget(
        chunks,
        max_tokens=config.max_context_tokens,
        overlap_dedupe_threshold=getattr(config, "context_overlap_dedupe_threshold", 0.8),
        ordering_policy=getattr(config, "context_ordering_policy", "relevance"),
    )
    context = builder.build_document_context_block(bounded)
    return bounded, context
