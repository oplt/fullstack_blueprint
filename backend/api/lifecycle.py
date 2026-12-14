import asyncio
import logging
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from time import perf_counter

from fastapi import FastAPI

from backend.core.cache import ping_redis, redis_client
from backend.core.config import settings
from backend.core.db.session import SessionLocal, engine
from backend.core.storage import object_storage
from backend.workers.async_dispatch import (
    log_eager_mode_startup_warning,
    shutdown_background_runtime,
)

logger = logging.getLogger("backend.startup")
_STARTUP_CHECK_TIMEOUT_SECONDS = 10.0


async def _verify_storage_at_startup() -> None:
    if not settings.STORAGE_BUCKET:
        return
    try:
        async with asyncio.timeout(_STARTUP_CHECK_TIMEOUT_SECONDS):
            await object_storage.ensure_bucket()
    except Exception:
        if settings.STORAGE_REQUIRED:
            raise
        logger.warning("Optional object storage unavailable at startup")


async def _recover_eager_speech_jobs() -> None:
    from backend.modules.speech.jobs import recover_speech_jobs  # noqa: PLC0415 - stt-gated

    while True:
        try:
            await recover_speech_jobs()
        except Exception:
            logger.exception("Eager speech job recovery failed")
        await asyncio.sleep(settings.CELERY_SPEECH_RECOVERY_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_app: FastAPI):  # noqa: C901, PLR0915
    stage = "startup"
    started = perf_counter()
    logger.info(
        "Application startup app=%s env=%s log_level=%s",
        settings.APP_NAME,
        settings.APP_ENV,
        settings.LOG_LEVEL.upper(),
        extra={"event": "application_starting", "operation": stage, "outcome": "started"},
    )
    try:
        async with AsyncExitStack() as resources:
            resources.push_async_callback(engine.dispose)
            resources.push_async_callback(redis_client.aclose)
            if settings.MESSAGING_ENABLED:
                from backend.modules.messaging.http_client import close_provider_http_client  # noqa: PLC0415

                resources.push_async_callback(close_provider_http_client)
            from backend.core.observability.service import close_observability_http_client  # noqa: PLC0415
            from backend.modules.ai.providers import close_ai_provider_http_clients  # noqa: PLC0415

            resources.push_async_callback(close_observability_http_client)
            resources.push_async_callback(close_ai_provider_http_clients)
            resources.push_async_callback(asyncio.to_thread, shutdown_background_runtime)

            log_eager_mode_startup_warning()
            logger.info(
                "Background execution mode=%s",
                "eager" if settings.CELERY_TASK_ALWAYS_EAGER else "celery",
            )
            if settings.RAG_ENABLED:
                from backend.modules.rag.config import validate_rag_config  # noqa: PLC0415 - rag-gated

                validate_rag_config()
            if settings.MEMORY_ENABLED:
                from backend.modules.memory.config import validate_memory_config  # noqa: PLC0415 - memory-gated
                from backend.modules.memory.provider import (  # noqa: PLC0415 - memory-gated
                    close_memory_providers,
                    initialize_memory_provider,
                )

                validate_memory_config()
                resources.push_async_callback(close_memory_providers)
                await initialize_memory_provider()
            if settings.AI_MCP_ENABLED:
                from backend.modules.mcp.registry import validate_configuration  # noqa: PLC0415 - mcp-gated

                validate_configuration()
            if settings.STT_ENABLED:
                from backend.modules.speech.config import validate_speech_config  # noqa: PLC0415 - stt-gated

                validate_speech_config()
            speech_warmup_task: asyncio.Task | None = None
            speech_recovery_task: asyncio.Task | None = None
            if settings.STT_ENABLED and settings.STT_PRELOAD_MODEL:
                from backend.modules.speech.provider import (  # noqa: PLC0415 - stt-gated
                    ConfigurableSpeechProvider,
                    shutdown_local_executor,
                )

                resources.push_async_callback(asyncio.to_thread, shutdown_local_executor)

                # Optional speech warmup must not delay core readiness. Load the
                # model in the background with the existing bounded timeout.
                async def _warmup_speech() -> None:
                    try:
                        await ConfigurableSpeechProvider().warmup()
                        logger.info("Local speech model preloaded")
                    except Exception as exc:
                        logger.warning("Local speech model preload failed: %s", type(exc).__name__)

                speech_warmup_task = asyncio.create_task(_warmup_speech())
            await _verify_storage_at_startup()
            async with asyncio.timeout(_STARTUP_CHECK_TIMEOUT_SECONDS):
                await ping_redis()
            logger.info("Redis connection established")
            async with asyncio.timeout(_STARTUP_CHECK_TIMEOUT_SECONDS):
                async with SessionLocal() as db:
                    if settings.RAG_ENABLED:
                        from backend.modules.rag.config import (  # noqa: PLC0415 - rag-gated
                            validate_rag_index_health,
                        )

                        await validate_rag_index_health(db)
            logger.info(
                "Application startup complete",
                extra={
                    "event": "application_ready",
                    "operation": stage,
                    "outcome": "success",
                    "duration_ms": round((perf_counter() - started) * 1000, 2),
                },
            )
            if settings.STT_ENABLED and settings.CELERY_TASK_ALWAYS_EAGER:
                speech_recovery_task = asyncio.create_task(_recover_eager_speech_jobs())
            try:
                yield
            finally:
                stage = "shutdown"
                started = perf_counter()
                logger.info(
                    "Application shutdown started",
                    extra={
                        "event": "application_stopping",
                        "operation": stage,
                        "outcome": "started",
                    },
                )
                if speech_warmup_task is not None and not speech_warmup_task.done():
                    speech_warmup_task.cancel()
                if speech_recovery_task is not None:
                    speech_recovery_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await speech_recovery_task
        logger.info(
            "Application shutdown complete",
            extra={
                "event": "application_stopped",
                "operation": stage,
                "outcome": "success",
                "duration_ms": round((perf_counter() - started) * 1000, 2),
            },
        )
    except Exception:
        logger.exception(
            "application_lifecycle_failed",
            extra={
                "event": "application_lifecycle_failed",
                "operation": stage,
                "outcome": "failure",
                "duration_ms": round((perf_counter() - started) * 1000, 2),
            },
        )
        raise
