import asyncio

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import text

from backend.core.cache import ping_redis, redis_client
from backend.core.config import settings
from backend.core.db.session import engine
from backend.core.observability.worker_health import healthy_worker_count
from backend.core.storage import object_storage

health_router = APIRouter(prefix="/health", tags=["health"])
_HEALTH_CHECK_TIMEOUT_SECONDS = 2.0


@health_router.get("/live")
async def live():
    return {"status": "ok"}


async def _storage_status() -> str:
    try:
        async with asyncio.timeout(_HEALTH_CHECK_TIMEOUT_SECONDS):
            return "ok" if await object_storage.check_connection() else "degraded"
    except Exception:
        return "degraded"


def _required_checks_ok(checks: dict[str, str]) -> bool:
    optional_checks = {"messaging"}
    if not settings.STORAGE_REQUIRED:
        optional_checks.add("storage")
    return all(value == "ok" for key, value in checks.items() if key not in optional_checks)


@health_router.get("/ready")
async def ready():
    if not settings.HEALTH_READY_PUBLIC and settings.is_production:
        raise HTTPException(status_code=404, detail="Not found")
    checks: dict[str, str] = {}

    try:
        async with asyncio.timeout(_HEALTH_CHECK_TIMEOUT_SECONDS):
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        checks["db"] = "ok"
    except Exception:
        checks["db"] = "error"

    try:
        async with asyncio.timeout(_HEALTH_CHECK_TIMEOUT_SECONDS):
            await ping_redis(redis_client)
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "error"

    if settings.STORAGE_BUCKET or settings.STORAGE_REQUIRED:
        checks["storage"] = await _storage_status()

    if settings.WORKER_HEALTH_REQUIRED:
        try:
            async with asyncio.timeout(_HEALTH_CHECK_TIMEOUT_SECONDS):
                checks["workers"] = "ok" if await healthy_worker_count() > 0 else "error"
        except Exception:
            checks["workers"] = "error"

    # Messaging readiness is informational unless its worker is explicitly
    # required; it must not mark unrelated modules unavailable.
    if settings.MESSAGING_ENABLED:
        try:
            async with asyncio.timeout(_HEALTH_CHECK_TIMEOUT_SECONDS):
                messaging_worker = False
                async for _key in redis_client.scan_iter(match="ga:messaging:worker:health:*"):
                    messaging_worker = True
                    break
            checks["messaging"] = "ok" if messaging_worker else "degraded"
        except Exception:
            checks["messaging"] = "error"

    all_ok = _required_checks_ok(checks)
    return JSONResponse(
        {"status": "ok" if all_ok else "degraded", "checks": checks},
        status_code=200 if all_ok else 503,
    )


@health_router.get("/workers")
async def workers():
    if not settings.HEALTH_READY_PUBLIC and settings.is_production:
        raise HTTPException(status_code=404, detail="Not found")
    try:
        async with asyncio.timeout(_HEALTH_CHECK_TIMEOUT_SECONDS):
            count = await healthy_worker_count()
    except Exception:
        return JSONResponse({"status": "error", "workers": 0}, status_code=503)
    return {"status": "ok" if count else "degraded", "workers": count}


@health_router.get("/version")
async def version():
    if not settings.HEALTH_VERSION_PUBLIC and settings.is_production:
        raise HTTPException(status_code=404, detail="Not found")
    return {
        "app": settings.APP_NAME,
        "env": settings.APP_ENV,
        "version": "0.1.0",
        "async_jobs": "celery",
    }
