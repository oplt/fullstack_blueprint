import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HealthStatus = Literal["healthy", "degraded", "down", "unknown", "not_configured"]
FrontendEventType = Literal["page_view", "web_vital", "javascript_error", "unhandled_rejection"]
WebVitalName = Literal["FCP", "LCP", "CLS", "INP"]
WebVitalRating = Literal["good", "needs-improvement", "poor"]


class FrontendTelemetryEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: FrontendEventType
    route: str = Field(default="/", min_length=1, max_length=160)
    metric: WebVitalName | None = None
    rating: WebVitalRating | None = None
    value: float | None = Field(default=None, ge=0, le=1_000_000, allow_inf_nan=False)

    @field_validator("route")
    @classmethod
    def normalize_route(cls, value: str) -> str:
        route = value.split("?", 1)[0].split("#", 1)[0].strip()
        if not route.startswith("/") or not re.fullmatch(r"/[A-Za-z0-9_:/.-]*", route):
            return "/unknown"
        route = re.sub(r"/[0-9a-f]{8}-[0-9a-f-]{27,}(?=/|$)", "/:id", route, flags=re.I)
        return re.sub(r"/\d+(?=/|$)", "/:id", route)

    @model_validator(mode="after")
    def validate_web_vital_fields(self) -> "FrontendTelemetryEvent":
        if self.event_type == "web_vital" and (self.metric is None or self.value is None):
            raise ValueError("web_vital events require metric and value")
        return self


class FrontendTelemetryBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[FrontendTelemetryEvent] = Field(min_length=1, max_length=25)


class ObservabilityToolLink(BaseModel):
    url: str | None
    configured: bool
    allowed: bool


class ObservabilityDashboards(BaseModel):
    application_overview: ObservabilityToolLink
    api: ObservabilityToolLink
    frontend: ObservabilityToolLink
    database: ObservabilityToolLink
    cache: ObservabilityToolLink
    workers: ObservabilityToolLink
    scheduled_tasks: ObservabilityToolLink
    errors: ObservabilityToolLink


class ObservabilityLinks(BaseModel):
    grafana_base_url: ObservabilityToolLink
    prometheus_url: ObservabilityToolLink
    tempo_explore_url: ObservabilityToolLink
    dashboards: ObservabilityDashboards


class ObservabilityStatusItem(BaseModel):
    status: HealthStatus
    detail: str
    url: str | None = None
    value: str | None = None
    queue_depth: int | None = None
    last_checked_at: str | None = None


class ObservabilityStatus(BaseModel):
    api: ObservabilityStatusItem
    frontend: ObservabilityStatusItem
    database: ObservabilityStatusItem
    cache: ObservabilityStatusItem
    workers: ObservabilityStatusItem
    background_jobs: ObservabilityStatusItem
    error_rate: ObservabilityStatusItem
    request_latency: ObservabilityStatusItem
    prometheus: ObservabilityStatusItem
    grafana: ObservabilityStatusItem
    tempo: ObservabilityStatusItem
