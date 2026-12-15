from backend.core.processing_policy import PolicyViolation
from backend.modules.ai.approval_service import (
    recover_executing_assistant_approvals_sync,
)
from backend.modules.ai.jobs import run_evaluation_sync
from backend.modules.meetings.jobs import (
    analyze_meeting_sync,
    recover_meeting_analysis_jobs_sync,
)
from backend.modules.memory.domain import PermanentExtractionError
from backend.modules.memory.jobs import (
    TURN_EXTRACTION_LEASE_SECONDS,
    enforce_memory_lifecycle_sync,
    extract_turn_memories_sync,
    reindex_native_memories_sync,
)
from backend.modules.notifications.jobs import send_email_sync
from backend.modules.rag.jobs import (
    build_embedding_index_sync,
    cleanup_document_sync,
    index_document_sync,
    recover_deleted_document_cleanup_sync,
)
from backend.modules.speech.jobs import (
    enforce_speech_retention_sync,
    process_speech_deletion_targets_sync,
    recover_speech_jobs_sync,
    transcribe_recording_sync,
)
from backend.workers.celery_app import celery_app


@celery_app.task(
    name="backend.workers.tasks.send_email_task",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=5,
)
def send_email_task(
    *,
    to: str,
    subject: str,
    html_body: str,
    text_body: str | None = None,
) -> None:
    send_email_sync(
        to=to,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
    )


@celery_app.task(
    name="backend.workers.tasks.index_rag_document_task",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=3,
)
def index_rag_document_task(*, document_id: str, user_id: str, job_id: str | None = None) -> None:
    index_document_sync(document_id=document_id, user_id=user_id, job_id=job_id)


@celery_app.task(
    name="backend.workers.tasks.build_rag_embedding_index_task",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=5,
)
def build_rag_embedding_index_task(*, index_version_id: str) -> None:
    build_embedding_index_sync(index_version_id=index_version_id)


@celery_app.task(
    name="backend.workers.tasks.cleanup_rag_document_task",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=5,
)
def cleanup_rag_document_task(
    *,
    document_id: str,
    user_id: str,
    storage_path: str | None,
) -> None:
    cleanup_document_sync(
        document_id=document_id,
        user_id=user_id,
        storage_path=storage_path,
    )


@celery_app.task(name="backend.workers.tasks.recover_rag_cleanup_task")
def recover_rag_cleanup_task(*, limit: int = 100) -> None:
    recover_deleted_document_cleanup_sync(limit=limit)


@celery_app.task(name="backend.workers.tasks.run_ai_evaluation_task")
def run_ai_evaluation_task(
    *,
    evaluation_run_id: str,
    user_id: str,
    dataset_id: str,
    prompt_version_id: str,
) -> None:
    run_evaluation_sync(
        evaluation_run_id=evaluation_run_id,
        user_id=user_id,
        dataset_id=dataset_id,
        prompt_version_id=prompt_version_id,
    )


@celery_app.task(name="backend.workers.tasks.recover_ai_evaluations_task")
def recover_ai_evaluations_task() -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.ai.jobs import recover_evaluations  # noqa: PLC0415
    from backend.workers.async_dispatch import run_async_in_sync_context  # noqa: PLC0415

    async def recover() -> None:
        async with SessionLocal() as db:
            await recover_evaluations(db)

    run_async_in_sync_context(recover())


@celery_app.task(
    name="backend.workers.tasks.extract_turn_memories_task",
    autoretry_for=(Exception,),
    dont_autoretry_for=(PolicyViolation, PermanentExtractionError),
    retry_backoff=TURN_EXTRACTION_LEASE_SECONDS,
    retry_jitter=False,
    max_retries=3,
)
def extract_turn_memories_task(
    *,
    user_id: str,
    agent_id: str,
    run_id: str | None,
    project_id: str | None,
    source_message_id: str,
    source_revision: str | None = None,
    source_kind: str | None = None,
    source_item_id: str | None = None,
    processing_policy: str | None = None,
    user_message: str | None = None,
    assistant_message: str | None = None,
) -> None:
    extract_turn_memories_sync(
        user_id=user_id,
        agent_id=agent_id,
        run_id=run_id,
        project_id=project_id,
        source_message_id=source_message_id,
        source_revision=source_revision,
        source_kind=source_kind,
        source_item_id=source_item_id,
        processing_policy=processing_policy,
        user_message=user_message,
        assistant_message=assistant_message,
    )


@celery_app.task(name="backend.workers.tasks.enforce_memory_lifecycle_task")
def enforce_memory_lifecycle_task(*, limit: int = 100) -> None:
    enforce_memory_lifecycle_sync(limit=limit)


@celery_app.task(name="backend.workers.tasks.reindex_native_memories_task")
def reindex_native_memories_task(*, limit: int = 100) -> None:
    reindex_native_memories_sync(limit=limit)


@celery_app.task(
    name="backend.workers.tasks.publish_outbox_events_task",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=8,
)
def publish_outbox_events_task(*, limit: int = 100) -> int:
    from backend.modules.events.jobs import publish_outbox_events_sync  # noqa: PLC0415 - worker task boundary

    return publish_outbox_events_sync(limit=limit)


@celery_app.task(
    name="backend.workers.tasks.transcribe_speech_recording_task",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=3,
)
def transcribe_speech_recording_task(
    *,
    recording_id: str,
    user_id: str,
    job_id: str,
) -> None:
    transcribe_recording_sync(
        recording_id=recording_id,
        user_id=user_id,
        job_id=job_id,
    )


@celery_app.task(name="backend.workers.tasks.recover_speech_jobs_task")
def recover_speech_jobs_task(*, limit: int = 100) -> None:
    recover_speech_jobs_sync(limit=limit)


@celery_app.task(
    name="backend.workers.tasks.analyze_meeting_task",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=2,
)
def analyze_meeting_task(*, analysis_run_id: str) -> None:
    analyze_meeting_sync(analysis_run_id=analysis_run_id)


@celery_app.task(name="backend.workers.tasks.recover_meeting_analysis_jobs_task")
def recover_meeting_analysis_jobs_task(*, limit: int = 100) -> None:
    recover_meeting_analysis_jobs_sync(limit=limit)


@celery_app.task(name="backend.workers.tasks.recover_assistant_approvals_task")
def recover_assistant_approvals_task(*, limit: int = 100) -> None:
    recover_executing_assistant_approvals_sync(limit=limit)


@celery_app.task(name="backend.workers.tasks.enforce_speech_retention_task")
def enforce_speech_retention_task(*, limit: int = 100) -> None:
    enforce_speech_retention_sync(limit=limit)


@celery_app.task(name="backend.workers.tasks.process_speech_deletions_task")
def process_speech_deletions_task(*, limit: int = 100) -> None:
    process_speech_deletion_targets_sync(limit=limit)
