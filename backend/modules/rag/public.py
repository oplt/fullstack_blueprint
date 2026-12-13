"""Document retirement operations participating in the caller's transaction."""

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.rag.jobs import enqueue_rag_event
from backend.modules.rag.repository import RagRepository

if TYPE_CHECKING:
    from backend.modules.rag.service import RagAiRetrieval

__all__ = [
    "DocumentProvenance",
    "create_ai_retrieval",
    "lock_document_provenance",
    "retire_document",
]


def create_ai_retrieval(db: AsyncSession) -> RagAiRetrieval:
    from backend.modules.rag.service import RagAiRetrieval  # noqa: PLC0415

    return RagAiRetrieval(db)


@dataclass(frozen=True, slots=True)
class DocumentProvenance:
    id: str
    meeting_id: str | None


async def lock_document_provenance(
    db: AsyncSession, document_id: str, user_id: str
) -> DocumentProvenance | None:
    document = await RagRepository(db).get_document(document_id, for_update=True)
    if document is None or document.user_id != user_id:
        return None
    metadata = json.loads(document.metadata_json or "{}")
    owner = metadata.get("meeting_id")
    return DocumentProvenance(document.id, owner if isinstance(owner, str) else None)


async def retire_document(
    db: AsyncSession, document_id: str, user_id: str
) -> tuple[str, str | None] | None:
    """Retire the owned index and queue cleanup atomically with source deletion."""
    repo = RagRepository(db)
    document = await repo.get_document(document_id, for_update=True)
    if document is None or document.user_id != user_id:
        return None
    await repo.soft_delete_document(document)
    await repo.cancel_active_ingestion_jobs(document.id)
    await enqueue_rag_event(
        db,
        operation="cleanup",
        document_id=document.id,
        user_id=document.user_id,
        storage_path=document.storage_path,
    )
    return document.user_id, document.project_id
