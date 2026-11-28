"""Celery entrypoint for outbox delivery."""

from __future__ import annotations

from backend.workers.async_dispatch import run_async_in_sync_context


def publish_outbox_events_sync(*, limit: int = 100) -> int:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle
    from backend.modules.events.handlers import build_event_handlers  # noqa: PLC0415 - avoids import cycle
    from backend.modules.events.service import OutboxService  # noqa: PLC0415 - avoids import cycle

    async def _run() -> int:
        from backend.core.config import settings  # noqa: PLC0415

        if settings.AI_ENABLED:
            from backend.modules.ai.jobs import recover_evaluations  # noqa: PLC0415

            async with SessionLocal() as recovery_db:
                await recover_evaluations(recovery_db)
        async with SessionLocal() as db:
            return await OutboxService(db).publish_pending(build_event_handlers(), limit=limit)

    return run_async_in_sync_context(_run())
