import asyncio
from unittest.mock import Mock, patch

import pytest
from backend.api.observability import record_frontend_event
from backend.core.observability.schemas import FrontendTelemetryEvent
from pydantic import ValidationError


def test_frontend_telemetry_normalizes_route_and_requires_vital_fields() -> None:
    event = FrontendTelemetryEvent(
        event_type="web_vital",
        route="/projects/123?tab=overview",
        metric="LCP",
        rating="good",
        value=1200,
    )

    assert event.route == "/projects/123"

    with pytest.raises(ValidationError):
        FrontendTelemetryEvent(event_type="web_vital", route="/admin")


def test_frontend_telemetry_records_page_view_without_authentication() -> None:
    metric = Mock()
    with patch(
        "backend.api.observability.prometheus_metrics.frontend_page_views_total",
        metric,
    ):
        response = asyncio.run(
            record_frontend_event(
                FrontendTelemetryEvent(event_type="page_view", route="/admin/observability")
            )
        )

    assert response.status_code == 204
    metric.labels.assert_called_once_with(route="/admin/observability")
    metric.labels.return_value.inc.assert_called_once_with()
