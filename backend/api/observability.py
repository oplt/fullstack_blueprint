from fastapi import APIRouter, Depends, Response

from backend.core.config import settings
from backend.core.observability import prometheus_metrics
from backend.core.observability.schemas import (
    FrontendTelemetryBatch,
    FrontendTelemetryEvent,
    ObservabilityLinks,
    ObservabilityStatus,
)
from backend.core.observability.service import ObservabilityService
from backend.modules.identity.dependencies import get_current_user
from backend.modules.identity.models import User

router = APIRouter()


@router.post("/frontend-events", status_code=204, include_in_schema=False)
async def record_frontend_event(
    payload: FrontendTelemetryBatch | FrontendTelemetryEvent,
) -> Response:
    events = payload.events if isinstance(payload, FrontendTelemetryBatch) else [payload]
    for event in events:
        if event.event_type == "page_view":
            prometheus_metrics.frontend_page_views_total.labels(route=event.route).inc()
        elif event.event_type in {"javascript_error", "unhandled_rejection"}:
            prometheus_metrics.frontend_errors_total.labels(
                kind=event.event_type,
                route=event.route,
            ).inc()
        elif event.metric is not None and event.rating is not None and event.value is not None:
            prometheus_metrics.frontend_web_vital_value.labels(
                metric=event.metric,
                rating=event.rating,
                route=event.route,
            ).observe(event.value)
    return Response(status_code=204)


@router.get("/links", response_model=ObservabilityLinks)
async def get_links(current_user: User = Depends(get_current_user)) -> ObservabilityLinks:
    return ObservabilityService(settings).get_links(is_admin=current_user.is_admin)


@router.get("/status", response_model=ObservabilityStatus)
async def get_status(current_user: User = Depends(get_current_user)) -> ObservabilityStatus:
    return await ObservabilityService(settings).get_status(is_admin=current_user.is_admin)
