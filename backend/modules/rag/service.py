from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.pagination import DEFAULT_PAGE_LIMIT
from backend.modules.rag.answers import RagAnswerService
from backend.modules.rag.config import RagConfig
from backend.modules.rag.domain import DocumentStatus, RetrievalRequest
from backend.modules.rag.ingestion import DocumentIngestionService
from backend.modules.rag.models import RagDocument
from backend.modules.rag.repository import RagRepository
from backend.modules.rag.retrieval import RetrievalService


class RagReadService(RagRepository):
    """Read-only RAG use cases with the repository's tenant-scoped queries."""


class RagPipelineService:
    """Canonical composition root for ingestion, retrieval, and answers."""

    def __init__(self, db: AsyncSession, config: RagConfig | None = None):
        self.config = config or RagConfig.from_settings()
        self.ingestion = DocumentIngestionService(db, self.config)
        self._db = db
        self._retrieval: RetrievalService | None = None
        self._answers: RagAnswerService | None = None

    @property
    def retrieval(self) -> RetrievalService:
        if self._retrieval is None:
            self._retrieval = RetrievalService(self._db, self.config)
        return self._retrieval

    @property
    def answers(self) -> RagAnswerService:
        if self._answers is None:
            self._answers = RagAnswerService(
                self._db,
                self.config,
                retrieval=self.retrieval,
            )
        return self._answers


_SAFE_FILENAME = re.compile(r"[^\w.\-]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class AiDocumentView:
    """Legacy /api/v1/ai/documents response shape backed by rag_documents."""

    id: str
    title: str
    description: str | None
    filename: str | None
    content_type: str
    size_bytes: int
    ingestion_status: str
    metadata_json: dict[str, Any]
    chunk_count: int
    created_at: datetime
    updated_at: datetime


def _map_ingestion_status(rag_status: str) -> str:
    if rag_status == DocumentStatus.INDEXED.value:
        return "completed"
    if rag_status == DocumentStatus.FAILED.value:
        return "failed"
    if rag_status in {
        DocumentStatus.PARSING.value,
        DocumentStatus.CHUNKING.value,
        DocumentStatus.EMBEDDING.value,
    }:
        return "processing"
    return "pending"


def _safe_stem(title: str) -> str:
    stem = _SAFE_FILENAME.sub("_", title.strip()) or "document"
    return stem[:200]


def _filename_for_text(title: str, content_type: str) -> str:
    stem = _safe_stem(title)
    if stem.endswith((".txt", ".md", ".csv")):
        return stem
    if content_type == "text/markdown":
        return f"{stem}.md"
    return f"{stem}.txt"


def rag_document_to_ai_view(document: RagDocument) -> AiDocumentView:
    metadata = public_document_metadata(document.metadata_json)
    title = metadata.get("title") or document.original_filename
    return AiDocumentView(
        id=document.id,
        title=title,
        description=metadata.get("description"),
        filename=document.original_filename,
        content_type=document.content_type,
        size_bytes=int(metadata.get("size_bytes") or 0),
        ingestion_status=_map_ingestion_status(document.status),
        metadata_json=metadata,
        chunk_count=int(metadata.get("chunk_count") or 0),
        created_at=document.created_at,
        updated_at=document.updated_at,
    )


def public_document_metadata(raw: str | None) -> dict[str, Any]:
    """Expose document metadata without its private object storage reference."""
    metadata = json.loads(raw or "{}")
    metadata.pop("storage_key", None)
    return metadata


class RagDocumentService:
    """Serves legacy /ai/documents* endpoints through the RAG document pipeline."""

    def __init__(self, db: AsyncSession, config: RagConfig | None = None):
        self.db = db
        self.config = config or RagConfig.from_settings()
        self.repo = RagRepository(db)
        self.ingestion = DocumentIngestionService(db, self.config)
        self.retrieval = RetrievalService(db, self.config)

    async def list_document_summary(self, user_id: str) -> list[AiDocumentView]:
        documents = await self.repo.list_document_summary(user_id)
        return [rag_document_to_ai_view(doc) for doc in documents]

    async def list_documents(
        self,
        user_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[AiDocumentView], int]:
        documents, total = await self.repo.list_documents_for_user(
            user_id, limit=limit, offset=offset
        )
        return [rag_document_to_ai_view(doc) for doc in documents], total

    async def get_document(self, user_id: str, document_id: str) -> AiDocumentView:
        document = await self.repo.get_document(document_id, user_id=user_id)
        if document is None or document.user_id != user_id:
            raise HTTPException(status_code=404, detail="Document not found")
        return rag_document_to_ai_view(document)

    async def create_from_text(
        self,
        *,
        user_id: str,
        organization_id: str | None = None,
        title: str,
        description: str | None,
        content: str,
        content_type: str,
        filename: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AiDocumentView:
        payload = content.encode("utf-8")
        resolved_filename = filename or _filename_for_text(title, content_type)
        document, _job, _raw_content = await self.ingestion.upload_document(
            user_id=user_id,
            organization_id=organization_id,
            filename=resolved_filename,
            content=payload,
            content_type=content_type,
            metadata={
                **(metadata or {}),
                "title": title,
                "description": description,
            },
        )
        return rag_document_to_ai_view(document)

    async def create_from_upload(
        self,
        *,
        user_id: str,
        file: UploadFile,
        description: str | None,
    ) -> AiDocumentView:
        title = file.filename or "Untitled document"
        document, _job, _raw_content = await self.ingestion.upload_document(
            user_id=user_id,
            filename=file.filename or "upload.bin",
            content_type=file.content_type or "application/octet-stream",
            metadata={
                "title": title,
                "description": description,
            },
            upload=file,
        )
        return rag_document_to_ai_view(document)

    async def retrieve_chunks(
        self,
        *,
        user_id: str,
        query: str,
        document_ids: list[str],
        top_k: int,
    ) -> list[dict[str, Any]]:
        if not document_ids:
            return []

        allowed = await self.repo.filter_document_ids_for_user(user_id, document_ids)
        if len(allowed) != len(document_ids):
            raise HTTPException(status_code=404, detail="One or more documents were not found")

        await self.db.commit()
        outcome = await self.retrieval.retrieve(
            RetrievalRequest(
                query=query,
                user_id=user_id,
                project_id=None,
                top_k=top_k,
                filters={"document_ids": document_ids},
            )
        )

        title_ids = {match.document_id for match in outcome.chunks}
        title_ids.update(document_ids)
        documents = await self.repo.get_documents_by_ids(list(title_ids), user_id=user_id)
        documents_by_id = {doc.id: doc for doc in documents}

        results: list[dict[str, Any]] = []
        for match in outcome.chunks:
            document = documents_by_id.get(match.document_id)
            title = (
                match.filename
                or (document.original_filename if document else None)
                or "Unknown document"
            )
            results.append(
                {
                    "document_id": match.document_id,
                    "chunk_id": match.chunk_id,
                    "document_title": title,
                    "chunk_index": match.chunk_index,
                    "score": match.score,
                    "content": match.content,
                }
            )
        return results


class RagAiRetrieval:
    def __init__(self, db: AsyncSession):
        self.db = db

    @property
    def documents(self) -> RagDocumentService:
        return RagDocumentService(self.db)

    async def build(
        self,
        *,
        query: str,
        user_id: str,
        agent_id: str,
        run_id: str | None,
        project_id: str | None,
        document_ids: list[str] | None,
        top_k: int,
    ):
        from backend.modules.rag.prompt_context_service import PromptContextService  # noqa: PLC0415 - optional context builder

        return await PromptContextService(self.db).build(
            query=query,
            user_id=user_id,
            agent_id=agent_id,
            run_id=run_id,
            project_id=project_id,
            document_ids=document_ids,
            top_k=top_k,
        )
