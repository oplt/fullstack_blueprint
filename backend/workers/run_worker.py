from backend.core.config import settings
from backend.workers.celery_app import celery_app


def main() -> None:
    queues = ",".join(
        dict.fromkeys(
            (
                settings.CELERY_TASK_DEFAULT_QUEUE,
                settings.CELERY_EMAIL_QUEUE,
                settings.CELERY_SPEECH_TRANSCRIBE_QUEUE,
                settings.CELERY_MEETING_ANALYSIS_QUEUE,
            )
        )
    )
    celery_app.worker_main(
        [
            "worker",
            f"--loglevel={settings.LOG_LEVEL}",
            "--queues",
            queues,
            "--concurrency",
            str(settings.CELERY_CONCURRENCY),
        ]
    )


if __name__ == "__main__":
    main()
