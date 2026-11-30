from __future__ import annotations

import logging

from sqlalchemy import text

from backend.core.config import settings
from backend.workers.async_dispatch import (
    dispatch_background_job,
    resolve_celery_task,
    run_async_in_sync_context,
)

logger = logging.getLogger(__name__)


def index_document_sync(
    *,
    document_id: str,
    user_id: str,
    job_id: str | None = None,
) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.rag.ingestion import DocumentIngestionService  # noqa: PLC0415 - avoids import cycle

    async def _run() -> None:
        async with SessionLocal() as db:
            service = DocumentIngestionService(db)
            await service.index_document(
                document_id=document_id,
                user_id=user_id,
                file_content=None,
                job_id=job_id,
            )

    try:
        logger.info(
            "RAG indexing started document=%s user=%s job=%s",
            document_id,
            user_id,
            job_id,
        )
        run_async_in_sync_context(_run())
        logger.info(
            "RAG indexing completed document=%s user=%s job=%s",
            document_id,
            user_id,
            job_id,
        )
    except Exception:
        logger.exception(
            "RAG indexing failed document=%s user=%s job=%s",
            document_id,
            user_id,
            job_id,
        )
        raise


async def queue_document_indexing(
    *,
    document_id: str,
    user_id: str,
    job_id: str | None = None,
) -> None:
    payload = {"document_id": document_id, "user_id": user_id}
    if job_id:
        payload["job_id"] = job_id

    celery_task = resolve_celery_task("index_rag_document_task")

    await dispatch_background_job(
        target=index_document_sync,
        kwargs={
            "document_id": document_id,
            "user_id": user_id,
            "job_id": job_id,
        },
        celery_task=celery_task,
        celery_kwargs=payload,
        queue=settings.CELERY_TASK_DEFAULT_QUEUE,
        job_name="rag-indexing",
    )
    logger.info("Queued RAG indexing for document=%s user=%s", document_id, user_id)


def cleanup_document_sync(
    *,
    document_id: str,
    user_id: str,
    storage_path: str | None,
) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.rag.ingestion import DocumentIngestionService  # noqa: PLC0415 - avoids import cycle

    async def _run() -> None:
        async with SessionLocal() as db:
            await DocumentIngestionService(db).cleanup_deleted_document(
                document_id=document_id,
                user_id=user_id,
                storage_path=storage_path,
            )

    run_async_in_sync_context(_run())


async def queue_document_cleanup(
    *,
    document_id: str,
    user_id: str,
    storage_path: str | None,
) -> None:
    celery_task = resolve_celery_task("cleanup_rag_document_task")

    payload = {
        "document_id": document_id,
        "user_id": user_id,
        "storage_path": storage_path,
    }
    await dispatch_background_job(
        target=cleanup_document_sync,
        kwargs=payload,
        celery_task=celery_task,
        celery_kwargs=payload,
        queue=settings.CELERY_TASK_DEFAULT_QUEUE,
        job_name="rag-document-cleanup",
    )
    logger.info("Queued RAG cleanup document=%s user=%s", document_id, user_id)


def build_embedding_index_sync(*, index_version_id: str) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.rag.indexing import (  # noqa: PLC0415
        EmbeddingIndexService,
        ann_index_name,
    )
    from backend.modules.rag.models import RagEmbeddingModel, RagIndexVersion  # noqa: PLC0415

    async def _run() -> None:
        async with SessionLocal() as db:
            index = await db.get(RagIndexVersion, index_version_id)
            if index is None:
                return
            service = EmbeddingIndexService(db)
            await service.acquire_lock(f"embedding-index-build:{index.id}")
            await db.refresh(index)
            if index.status == "active":
                await service.refresh_index_counts(index)
                await db.commit()
                return
            model = await db.get(RagEmbeddingModel, index.embedding_model_id)
            if model is None:
                raise RuntimeError(f"Embedding model missing for index {index.id}")
            await service.ensure_ann_index(index=index, model=model, concurrently=True)
            await service.refresh_index_counts(index)
            if index.vector_count < 1:
                raise RuntimeError(f"Embedding index {index.id} has no vectors to activate")
            index_state = (
                await db.execute(
                    text(
                        """
                        SELECT i.indisvalid, i.indisready
                        FROM pg_class c
                        JOIN pg_index i ON i.indexrelid = c.oid
                        WHERE c.relname = :index_name
                        """
                    ),
                    {"index_name": ann_index_name(index.id)},
                )
            ).first()
            if index_state is None or not index_state[0] or not index_state[1]:
                raise RuntimeError(f"Embedding index {index.id} is not valid and ready")
            await service.activate(index)
            await db.commit()

    run_async_in_sync_context(_run())


async def queue_embedding_index_build(*, index_version_id: str) -> None:
    celery_task = resolve_celery_task("build_rag_embedding_index_task")
    payload = {"index_version_id": index_version_id}
    await dispatch_background_job(
        target=build_embedding_index_sync,
        kwargs=payload,
        celery_task=celery_task,
        celery_kwargs=payload,
        queue=settings.CELERY_TASK_DEFAULT_QUEUE,
        job_name="rag-embedding-index-build",
    )
    logger.info("Queued RAG embedding index build index=%s", index_version_id)


async def enqueue_rag_event(db, *, operation: str, document_id: str, **payload) -> None:
    from backend.modules.events.domain import DomainEvent  # noqa: PLC0415
    from backend.modules.events.service import OutboxService  # noqa: PLC0415

    await OutboxService(db).enqueue(
        DomainEvent(
            event_type=f"rag.{operation}.queued.v1",
            aggregate_type="rag_document",
            aggregate_id=document_id,
            producer="rag",
            payload={"document_id": document_id, **payload},
        )
    )


async def publish_rag_event(event) -> None:
    if event.event_type == "rag.index.queued.v1":
        if not settings.RAG_ENABLED:
            raise RuntimeError("RAG is disabled")
        await queue_document_indexing(**event.payload)
    elif event.event_type == "rag.cleanup.queued.v1":
        await queue_document_cleanup(**event.payload)
    elif event.event_type == "rag.index_build.queued.v1":
        await queue_embedding_index_build(**event.payload)
    else:
        raise ValueError("Unknown RAG event type")


def recover_deleted_document_cleanup_sync(*, limit: int = 100) -> None:
    from datetime import UTC, datetime  # noqa: PLC0415

    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.rag.repository import RagRepository  # noqa: PLC0415

    async def _run() -> None:
        async with SessionLocal() as db:
            documents = await RagRepository(db).list_deleted_documents_pending_cleanup(limit=limit)
            for document in documents:
                await enqueue_rag_event(
                    db,
                    operation="cleanup",
                    document_id=document.id,
                    user_id=document.user_id,
                    storage_path=document.storage_path,
                )
                document.updated_at = datetime.now(UTC)
            await db.commit()

    run_async_in_sync_context(_run())
