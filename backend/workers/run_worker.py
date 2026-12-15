import argparse
import os
import sys

from backend.core.config import settings
from backend.core.observability.logging import setup_logging
from backend.workers.celery_app import celery_app


def worker_queues(profile: str) -> tuple[str, ...]:
    groups = {
        "general": (settings.CELERY_TASK_DEFAULT_QUEUE, settings.CELERY_EMAIL_QUEUE),
        "speech": (
            settings.CELERY_SPEECH_INTERACTIVE_QUEUE,
            settings.CELERY_SPEECH_TRANSCRIBE_QUEUE,
        ),
        "meeting-speech": (settings.CELERY_SPEECH_MEETINGS_QUEUE,),
        "meeting-analysis": (settings.CELERY_MEETING_ANALYSIS_QUEUE,),
    }
    selected = tuple(
        queue for name, queues in groups.items() if profile in {"all", name} for queue in queues
    )
    return tuple(dict.fromkeys(selected))


def main(argv: list[str] | None = None) -> None:
    setup_logging(service="worker")
    parser = argparse.ArgumentParser(description="Run one Celery worker pool")
    parser.add_argument(
        "--profile",
        choices=("all", "general", "speech", "meeting-speech", "meeting-analysis"),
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
