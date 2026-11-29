from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from backend.core.db import session as db_session
from backend.modules.rag import jobs as rag_jobs
from backend.modules.rag import repository as rag_repository
from backend.modules.rag import storage as rag_storage
from backend.modules.rag.ingestion import DocumentIngestionService


@pytest.mark.asyncio
async def test_indexing_stops_when_rag_is_disabled() -> None:
    service = object.__new__(DocumentIngestionService)
    service.config = SimpleNamespace(enabled=False)

    with pytest.raises(HTTPException) as error:
        await service.index_document(
            document_id="doc-1",
            user_id="user-1",
        )

    assert error.value.status_code == 503


@pytest.mark.asyncio
async def test_cleanup_dispatch_works_after_rag_is_disabled(monkeypatch) -> None:
    monkeypatch.setattr(rag_jobs.settings, "RAG_ENABLED", False)
    cleanup = AsyncMock()
    monkeypatch.setattr(rag_jobs, "queue_document_cleanup", cleanup)
    event = SimpleNamespace(
        event_type="rag.cleanup.queued.v1",
        payload={"document_id": "doc", "user_id": "user", "storage_path": "key"},
    )
    await rag_jobs.publish_rag_event(event)
    cleanup.assert_awaited_once_with(**event.payload)


@pytest.mark.asyncio
async def test_document_storage_deletion_propagates_failure_for_retry(monkeypatch) -> None:
    delete = AsyncMock(side_effect=RuntimeError("storage unavailable"))
    monkeypatch.setattr(rag_storage.object_storage, "delete_object_or_raise", delete)

    with pytest.raises(RuntimeError, match="storage unavailable"):
        await rag_storage.FileStorageAdapter().delete_document("document-key")

    delete.assert_awaited_once_with("document-key")


def test_deleted_document_cleanup_recovery_requeues_outbox_event(monkeypatch) -> None:
    document = SimpleNamespace(id="doc", user_id="user", storage_path="object", updated_at=None)
    repo = SimpleNamespace(
        list_deleted_documents_pending_cleanup=AsyncMock(return_value=[document])
    )
    db = SimpleNamespace(commit=AsyncMock())

    class SessionContext:
        async def __aenter__(self):
            return db

        async def __aexit__(self, *_args):
            return None

    monkeypatch.setattr(db_session, "SessionLocal", SessionContext)
    monkeypatch.setattr(rag_repository, "RagRepository", lambda _db: repo)
    enqueue = AsyncMock()
    monkeypatch.setattr(rag_jobs, "enqueue_rag_event", enqueue)

    rag_jobs.recover_deleted_document_cleanup_sync()

    enqueue.assert_awaited_once_with(
        db, operation="cleanup", document_id="doc", user_id="user", storage_path="object"
    )
    assert document.updated_at is not None


@pytest.mark.asyncio
async def test_meeting_transcript_upload_never_reuses_another_document() -> None:
    service = object.__new__(DocumentIngestionService)
    service.db = SimpleNamespace()
    service.config = SimpleNamespace(enabled=True, allowed_file_types={"txt"}, max_file_bytes=1024)
    service.policy = SimpleNamespace(is_allowed_file_type=lambda *_args: True)
    service.storage = SimpleNamespace(
        store_document=AsyncMock(side_effect=RuntimeError("captured"))
    )
    with pytest.raises(RuntimeError, match="captured"):
        await service.upload_document(
            user_id="user",
            filename="meeting.txt",
            content=b"secret",
            content_type="text/plain",
            metadata={"meeting_id": "meeting"},
        )
    assert service.storage.store_document.await_args.kwargs["dedupe_lookup"] is None
