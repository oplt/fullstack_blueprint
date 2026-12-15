import asyncio
from unittest.mock import AsyncMock, patch

import httpx
from backend.core.config import settings
from backend.core.observability.service import ObservabilityService, build_public_url


def test_public_url_rejects_credentials_and_url_controls() -> None:
    assert build_public_url("https://user:password@example.com") is None
    assert build_public_url("https://example.com\r\n.evil.test") is None
    assert build_public_url("https://example.com", "//evil.test") == "https://example.com/evil.test"


def test_public_url_joins_configured_path() -> None:
    assert build_public_url("https://example.com/monitoring/", "/graph") == (
        "https://example.com/monitoring/graph"
    )


def test_http_status_marks_successful_responses_and_redirects_healthy() -> None:
    service = ObservabilityService(settings)

    async def response(status_code: int):
        with patch(
            "backend.core.observability.service._get_observability_http_client"
        ) as get_client:
            get_client.return_value.get = AsyncMock(
                return_value=httpx.Response(
                    status_code, request=httpx.Request("GET", "https://example.com")
                )
            )
            return await service._http_status("https://example.com", "Grafana", "now")

    assert asyncio.run(response(401)).status == "degraded"
    assert asyncio.run(response(200)).status == "healthy"
    assert asyncio.run(response(302)).status == "healthy"


def test_prometheus_statuses_are_derived_from_query_results() -> None:
    service = ObservabilityService(settings)

    async def statuses():
        with patch(
            "backend.core.observability.service._get_observability_http_client"
        ) as get_client:
            client = get_client.return_value
            client.get = AsyncMock(
                side_effect=[
                    httpx.Response(
                        200,
                        json={"data": {"result": [{"value": ["0", "0.02"]}]}},
                        request=httpx.Request("GET", "https://example.com"),
                    ),
                    httpx.Response(
                        200,
                        json={"data": {"result": [{"value": ["0", "0.4"]}]}},
                        request=httpx.Request("GET", "https://example.com"),
                    ),
                ]
            )
            return await asyncio.gather(
                service._error_rate_status("https://example.com", "now"),
                service._latency_status("https://example.com", "now"),
            )

    error_rate, latency = asyncio.run(statuses())
    assert error_rate.status == "healthy"
    assert error_rate.value == "2.00%"
    assert latency.status == "healthy"
    assert latency.value == "400 ms"


def test_prometheus_status_is_unknown_without_metric_samples() -> None:
    service = ObservabilityService(settings)

    async def status():
        with patch(
            "backend.core.observability.service._get_observability_http_client"
        ) as get_client:
            get_client.return_value.get = AsyncMock(
                return_value=httpx.Response(
                    200,
                    json={"data": {"result": []}},
                    request=httpx.Request("GET", "https://example.com"),
                )
            )
            return await service._error_rate_status("https://example.com", "now")

    assert asyncio.run(status()).status == "unknown"
