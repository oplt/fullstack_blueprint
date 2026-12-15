import asyncio
import logging
from datetime import UTC, datetime
from http import HTTPStatus
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import text

from backend.core.cache import (
    OBSERVABILITY_STATUS_CACHE_KEY,
    cache_get_or_load_model,
    ping_redis,
)
from backend.core.config import Settings
from backend.core.db.session import engine
from backend.core.observability.schemas import (
    ObservabilityDashboards,
    ObservabilityLinks,
    ObservabilityStatus,
    ObservabilityStatusItem,
    ObservabilityToolLink,
)
from backend.core.observability.worker_health import (
    missing_required_queues,
    queue_depths,
    worker_queue_snapshot,
)

TECHNICAL_ACCESS_REQUIRED = True
ERROR_RATE_DEGRADED_THRESHOLD = 0.05
LATENCY_DEGRADED_THRESHOLD_SECONDS = 1.0
logger = logging.getLogger(__name__)

_observability_http_client: httpx.AsyncClient | None = None


def _get_observability_http_client() -> httpx.AsyncClient:
    global _observability_http_client  # noqa: PLW0603 - process-lifetime shared client
    if _observability_http_client is None or _observability_http_client.is_closed:
        _observability_http_client = httpx.AsyncClient(timeout=1.5, follow_redirects=False)
    return _observability_http_client


async def close_observability_http_client() -> None:
    global _observability_http_client  # noqa: PLW0603 - process-lifetime shared client
    if _observability_http_client is not None and not _observability_http_client.is_closed:
        await _observability_http_client.aclose()
    _observability_http_client = None


def build_public_url(base_url: str, path: str = "") -> str | None:
    base = base_url.strip()
    if not base:
        return None
    normalized_path = path.strip()
    if any(
        not character.isprintable() or character == "\\" for character in base + normalized_path
    ):
        return None
    try:
        parts = urlsplit(base)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
        ):
            return None
        _port = parts.port
    except ValueError:
        return None

    normalized_base_path = parts.path.rstrip("/")
    if normalized_path:
        if "?" in normalized_path or "#" in normalized_path:
            return None
        normalized_path = "/" + normalized_path.strip("/")
    joined_path = f"{normalized_base_path}{normalized_path}" or "/"

    return urlunsplit((parts.scheme, parts.netloc, joined_path, "", ""))


def _tool_link(url: str | None, allowed: bool) -> ObservabilityToolLink:
    return ObservabilityToolLink(
        url=url if allowed else None,
        configured=url is not None,
        allowed=allowed,
    )


class ObservabilityService:
    def __init__(self, settings: Settings):
        self._settings = settings

    def get_links(self, *, is_admin: bool) -> ObservabilityLinks:
        has_technical_access = is_admin
        grafana_base = build_public_url(self._settings.GRAFANA_PUBLIC_URL)
        prometheus_graph = build_public_url(self._settings.PROMETHEUS_PUBLIC_URL, "/graph")
        tempo_explore = build_public_url(
            self._settings.GRAFANA_PUBLIC_URL,
            self._settings.GRAFANA_TEMPO_EXPLORE_PATH,
        )

        def dashboard(path: str) -> ObservabilityToolLink:
            url = (
                build_public_url(self._settings.GRAFANA_PUBLIC_URL, path) if path.strip() else None
            )
            return _tool_link(url, has_technical_access)

        return ObservabilityLinks(
            grafana_base_url=_tool_link(grafana_base, has_technical_access),
            prometheus_url=_tool_link(prometheus_graph, has_technical_access),
            tempo_explore_url=_tool_link(tempo_explore, has_technical_access),
            dashboards=ObservabilityDashboards(
                application_overview=dashboard(self._settings.GRAFANA_APP_OVERVIEW_DASHBOARD_PATH),
                api=dashboard(self._settings.GRAFANA_API_DASHBOARD_PATH),
                frontend=dashboard(self._settings.GRAFANA_FRONTEND_DASHBOARD_PATH),
                database=dashboard(self._settings.GRAFANA_DATABASE_DASHBOARD_PATH),
                cache=dashboard(self._settings.GRAFANA_CACHE_DASHBOARD_PATH),
                workers=dashboard(self._settings.GRAFANA_WORKERS_DASHBOARD_PATH),
                scheduled_tasks=dashboard(self._settings.GRAFANA_SCHEDULED_TASKS_DASHBOARD_PATH),
                errors=dashboard(self._settings.GRAFANA_ERRORS_DASHBOARD_PATH),
            ),
        )

    async def get_status(self, *, is_admin: bool) -> ObservabilityStatus:
        status = await cache_get_or_load_model(
            OBSERVABILITY_STATUS_CACHE_KEY,
            ObservabilityStatus,
            ttl_seconds=self._settings.CACHE_OBSERVABILITY_STATUS_TTL_SECONDS,
            loader=self._build_status,
        )
        if is_admin:
            return status
        return status.model_copy(
            update={
                field: item.model_copy(update={"url": None})
                for field, item in status
                if field in {"prometheus", "grafana", "tempo"}
            }
        )

    async def _build_status(self) -> ObservabilityStatus:
        checked_at = datetime.now(UTC).isoformat()

        prometheus_url = build_public_url(self._settings.PROMETHEUS_PUBLIC_URL)
        grafana_url = build_public_url(self._settings.GRAFANA_PUBLIC_URL)
        tempo_url = build_public_url(self._settings.TEMPO_PUBLIC_URL, "/ready")
        frontend_url = build_public_url(self._settings.FRONTEND_URL)

        database, cache, prometheus, grafana, tempo, frontend, workers = await asyncio.gather(
            self._database_status(checked_at),
            self._cache_status(checked_at),
            self._http_status(prometheus_url, "Prometheus", checked_at),
            self._http_status(grafana_url, "Grafana", checked_at),
            self._http_status(tempo_url, "Tempo", checked_at),
            self._http_status(frontend_url, "Frontend", checked_at),
            self._worker_status(checked_at),
        )

        error_rate, request_latency = await asyncio.gather(
            self._error_rate_status(prometheus_url, checked_at),
            self._latency_status(prometheus_url, checked_at),
        )

        return ObservabilityStatus(
            api=ObservabilityStatusItem(
                status="healthy",
                detail="API is responding",
                last_checked_at=checked_at,
            ),
            frontend=frontend,
            database=database,
            cache=cache,
            workers=workers,
            background_jobs=workers.model_copy(
                update={"detail": f"Background jobs: {workers.detail}"}
            ),
            error_rate=error_rate,
            request_latency=request_latency,
            prometheus=prometheus,
            grafana=grafana,
            tempo=tempo,
        )

    async def _prometheus_query(self, base_url: str | None, query: str) -> float | None:
        if not base_url:
            return None
        query_url = build_public_url(base_url, "/api/v1/query")
        if not query_url:
            return None
        try:
            response = await _get_observability_http_client().get(
                query_url,
                params={"query": query},
            )
            response.raise_for_status()
            payload = response.json()
            result = payload["data"]["result"]
            if not result:
                return None
            return float(result[0]["value"][1])
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
            return None

    async def _error_rate_status(
        self, prometheus_url: str | None, checked_at: str
    ) -> ObservabilityStatusItem:
        value = await self._prometheus_query(
            prometheus_url,
            'sum(rate(http_requests_total{status_code=~"5.."}[5m])) / '
            "clamp_min(sum(rate(http_requests_total[5m])), 0.001)",
        )
        if value is None:
            return ObservabilityStatusItem(
                status="unknown",
                detail="Error-rate metrics are unavailable",
                last_checked_at=checked_at,
            )
        return ObservabilityStatusItem(
            status="healthy" if value < ERROR_RATE_DEGRADED_THRESHOLD else "degraded",
            detail="5xx request rate over the last 5 minutes",
            value=f"{value:.2%}",
            last_checked_at=checked_at,
        )

    async def _latency_status(
        self, prometheus_url: str | None, checked_at: str
    ) -> ObservabilityStatusItem:
        value = await self._prometheus_query(
            prometheus_url,
            "histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[5m])) by (le))",
        )
        if value is None:
            return ObservabilityStatusItem(
                status="unknown",
                detail="Request-latency metrics are unavailable",
                last_checked_at=checked_at,
            )
        return ObservabilityStatusItem(
            status="healthy" if value < LATENCY_DEGRADED_THRESHOLD_SECONDS else "degraded",
            detail="95th percentile request latency over the last 5 minutes",
            value=f"{value * 1000:.0f} ms",
            last_checked_at=checked_at,
        )

    async def _worker_status(self, checked_at: str) -> ObservabilityStatusItem:
        try:
            (count, queues), depths = await asyncio.gather(worker_queue_snapshot(), queue_depths())
            try:
                from backend.core.observability import prometheus_metrics  # noqa: PLC0415 - optional metrics

                for queue, depth in depths.items():
                    prometheus_metrics.worker_queue_depth.labels(queue=queue).set(depth)
            except (ImportError, AttributeError, ValueError) as exc:
                logger.debug("Worker queue metrics unavailable error_type=%s", type(exc).__name__)
            total_depth = sum(depths.values())
            missing = missing_required_queues(queues, self._settings)
            return ObservabilityStatusItem(
                status="healthy"
                if self._settings.CELERY_TASK_ALWAYS_EAGER or (count and not missing)
                else "degraded",
                detail=f"{count} worker(s) reporting healthy; "
                f"missing required queues: {', '.join(missing) if missing else 'none'}",
                queue_depth=total_depth,
                last_checked_at=checked_at,
            )
        except Exception:
            return ObservabilityStatusItem(
                status="unknown",
                detail="Worker health is unavailable",
                queue_depth=None,
                last_checked_at=checked_at,
            )

    async def _database_status(self, checked_at: str) -> ObservabilityStatusItem:
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return ObservabilityStatusItem(
                status="healthy",
                detail="Database connection OK",
                last_checked_at=checked_at,
            )
        except Exception:
            return ObservabilityStatusItem(
                status="down",
                detail="Database connection failed",
                last_checked_at=checked_at,
            )

    async def _cache_status(self, checked_at: str) -> ObservabilityStatusItem:
        try:
            await ping_redis()
            return ObservabilityStatusItem(
                status="healthy",
                detail="Redis connection OK",
                last_checked_at=checked_at,
            )
        except Exception:
            return ObservabilityStatusItem(
                status="unknown",
                detail="Cache check is unavailable",
                last_checked_at=checked_at,
            )

    async def _http_status(
        self,
        url: str | None,
        service_name: str,
        checked_at: str,
    ) -> ObservabilityStatusItem:
        if not url:
            return ObservabilityStatusItem(
                status="not_configured",
                detail=f"{service_name} URL is not configured",
                url=None,
                last_checked_at=checked_at,
            )

        try:
            client = _get_observability_http_client()
            response = await client.get(url)
            if HTTPStatus.OK <= response.status_code < HTTPStatus.BAD_REQUEST:
                return ObservabilityStatusItem(
                    status="healthy",
                    detail=f"{service_name} is reachable",
                    url=url,
                    last_checked_at=checked_at,
                )
            return ObservabilityStatusItem(
                status="degraded",
                detail=f"{service_name} returned HTTP {response.status_code}",
                url=url,
                last_checked_at=checked_at,
            )
        except httpx.RequestError:
            return ObservabilityStatusItem(
                status="down",
                detail=f"{service_name} is not reachable",
                url=url,
                last_checked_at=checked_at,
            )
