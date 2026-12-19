import argparse
import os
import sys

from backend.core.config import settings
from backend.core.observability.logging import setup_logging
from backend.workers.celery_app import celery_app


def worker_profiles() -> dict[str, tuple[str, ...]]:
    return {
        "general": (settings.CELERY_TASK_DEFAULT_QUEUE, settings.CELERY_EMAIL_QUEUE),
        "maintenance": (settings.CELERY_MAINTENANCE_QUEUE,),
        "rag": (settings.CELERY_RAG_QUEUE,),
        "ai-batch": (settings.CELERY_AI_BATCH_QUEUE,),
        "speech": (
            settings.CELERY_SPEECH_INTERACTIVE_QUEUE,
            settings.CELERY_SPEECH_TRANSCRIBE_QUEUE,
        ),
        "speech-interactive": (settings.CELERY_SPEECH_INTERACTIVE_QUEUE,),
        "speech-batch": (settings.CELERY_SPEECH_TRANSCRIBE_QUEUE,),
        "meeting-speech": (settings.CELERY_SPEECH_MEETINGS_QUEUE,),
        "meeting-analysis": (settings.CELERY_MEETING_ANALYSIS_QUEUE,),
    }


def worker_queues(profile: str) -> tuple[str, ...]:
    groups = worker_profiles()
    if profile == "all":
        selected = tuple(queue for queues in groups.values() for queue in queues)
    else:
        selected = groups[profile]
    return tuple(dict.fromkeys(selected))


def main(argv: list[str] | None = None) -> None:
    setup_logging(service="worker")
    parser = argparse.ArgumentParser(description="Run one Celery worker pool")
    parser.add_argument(
        "--profile",
        choices=("all", *worker_profiles()),
        default="all",
    )
    parser.add_argument("--concurrency", type=int, default=None)
    parser.add_argument(
        "--hostname", default=None, help="Unique Celery node name when running multiple pools"
    )
    args = parser.parse_args(argv if argv is not None else [])
    concurrency = (
        args.concurrency
        if args.concurrency is not None
        else settings.CELERY_CONCURRENCY
        if args.profile == "all"
        else 1
    )
    if concurrency < 1:
        parser.error("--concurrency must be at least 1")
    celery_app.worker_main(
        [
            "worker",
            f"--loglevel={settings.LOG_LEVEL}",
            "--queues",
            ",".join(worker_queues(args.profile)),
            "--hostname",
            args.hostname or f"{args.profile}-{os.getpid()}@%h",
            "--concurrency",
            str(concurrency),
        ]
    )


if __name__ == "__main__":
    main(sys.argv[1:])
