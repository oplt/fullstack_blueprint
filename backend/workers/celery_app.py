from celery import Celery

from backend.core.config import settings
from backend.core.observability.logging import setup_logging

setup_logging()

celery_app = Celery(
    "fullstack_blueprint",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["backend.workers.tasks"],
)

celery_app.conf.update(
    task_default_queue=settings.CELERY_TASK_DEFAULT_QUEUE,
    task_routes={
        "backend.workers.tasks.send_email_task": {"queue": settings.CELERY_EMAIL_QUEUE},
        "backend.workers.tasks.index_rag_document_task": {"queue": settings.CELERY_RAG_QUEUE},
        "backend.workers.tasks.build_rag_embedding_index_task": {
            "queue": settings.CELERY_RAG_QUEUE
        },
        "backend.workers.tasks.cleanup_rag_document_task": {"queue": settings.CELERY_RAG_QUEUE},
        "backend.workers.tasks.run_ai_evaluation_task": {"queue": settings.CELERY_AI_BATCH_QUEUE},
        "backend.workers.tasks.extract_turn_memories_task": {
            "queue": settings.CELERY_AI_BATCH_QUEUE
        },
        "backend.workers.tasks.recover_*": {"queue": settings.CELERY_MAINTENANCE_QUEUE},
        "backend.workers.tasks.publish_outbox_events_task": {
            "queue": settings.CELERY_MAINTENANCE_QUEUE
        },
        "backend.workers.tasks.enforce_*": {"queue": settings.CELERY_MAINTENANCE_QUEUE},
        "backend.workers.tasks.reindex_native_memories_task": {"queue": settings.CELERY_RAG_QUEUE},
        "backend.workers.tasks.process_speech_deletions_task": {
            "queue": settings.CELERY_MAINTENANCE_QUEUE
        },
        "backend.workers.tasks.transcribe_speech_recording_task": {
            "queue": settings.CELERY_SPEECH_TRANSCRIBE_QUEUE
        },
        "backend.workers.tasks.analyze_meeting_task": {
            "queue": settings.CELERY_MEETING_ANALYSIS_QUEUE
        },
    },
    beat_schedule={
        "recover-ai-evaluations": {
            "task": "backend.workers.tasks.recover_ai_evaluations_task",
            "schedule": 60,
        },
        "publish-outbox-events": {
            "task": "backend.workers.tasks.publish_outbox_events_task",
            "schedule": settings.CELERY_OUTBOX_PUBLISH_INTERVAL_SECONDS,
            "kwargs": {"limit": 100},
        },
        "recover-speech-jobs": {
            "task": "backend.workers.tasks.recover_speech_jobs_task",
            "schedule": settings.CELERY_SPEECH_RECOVERY_INTERVAL_SECONDS,
            "kwargs": {"limit": 100},
        },
        "recover-meeting-analysis": {
            "task": "backend.workers.tasks.recover_meeting_analysis_jobs_task",
            "schedule": settings.CELERY_MEETING_ANALYSIS_RECOVERY_INTERVAL_SECONDS,
            "kwargs": {"limit": settings.MEETING_ANALYSIS_RECOVERY_LIMIT},
        },
        "recover-assistant-approvals": {
            "task": "backend.workers.tasks.recover_assistant_approvals_task",
            "schedule": 120,
            "kwargs": {"limit": 100},
        },
        "enforce-speech-retention": {
            "task": "backend.workers.tasks.enforce_speech_retention_task",
            "schedule": 3600,
            "kwargs": {"limit": 100},
        },
        "enforce-memory-lifecycle": {
            "task": "backend.workers.tasks.enforce_memory_lifecycle_task",
            "schedule": 600,
            "kwargs": {"limit": 100},
        },
        "reindex-native-memories": {
            "task": "backend.workers.tasks.reindex_native_memories_task",
            "schedule": 3600,
            "kwargs": {"limit": 100},
        },
        "process-speech-deletions": {
            "task": "backend.workers.tasks.process_speech_deletions_task",
            "schedule": 600,
            "kwargs": {"limit": 100},
        },
        "recover-rag-cleanup": {
            "task": "backend.workers.tasks.recover_rag_cleanup_task",
            "schedule": 600,
            "kwargs": {"limit": 100},
        },
    },
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    result_expires=settings.CELERY_RESULT_EXPIRES_SECONDS,
    broker_connection_retry_on_startup=True,
    broker_connection_timeout=5,
    task_publish_retry=True,
    task_publish_retry_policy={
        "max_retries": 2,
        "interval_start": 0,
        "interval_step": 0.2,
        "interval_max": 0.5,
    },
    task_track_started=True,
    worker_send_task_events=settings.CELERY_TASK_EVENTS_ENABLED,
    task_send_sent_event=settings.CELERY_TASK_EVENTS_ENABLED,
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_time_limit=settings.CELERY_TASK_TIME_LIMIT_SECONDS,
    task_soft_time_limit=settings.CELERY_TASK_SOFT_TIME_LIMIT_SECONDS,
    broker_transport_options={
        "global_keyprefix": settings.CELERY_BROKER_KEY_PREFIX,
        "socket_connect_timeout": 5,
        "socket_timeout": 5,
        "retry_on_timeout": False,
        "visibility_timeout": settings.CELERY_BROKER_VISIBILITY_TIMEOUT_SECONDS,
    },
    result_backend_transport_options={"global_keyprefix": settings.CELERY_BROKER_KEY_PREFIX},
    timezone="UTC",
    enable_utc=True,
)

import backend.workers.logging_hooks  # noqa: F401,E402 — register Celery signal handlers
