from __future__ import annotations

import logging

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
    if not settings.RAG_ENABLED:
        raise RuntimeError("RAG is disabled")
    if event.event_type == "rag.index.queued.v1":
        await queue_document_indexing(**event.payload)
    else:
        await queue_document_cleanup(**event.payload)
