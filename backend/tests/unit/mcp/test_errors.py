from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from backend.modules.integrations.service import IntegrationRegistry
from backend.modules.mcp.client import _result_payload
from backend.modules.mcp.errors import McpErrorKind, remote_error


@pytest.mark.parametrize(
    ("upstream", "status", "kind"),
    [
        (401, 409, McpErrorKind.AUTH_REQUIRED),
        (403, 403, McpErrorKind.FORBIDDEN),
        (429, 429, McpErrorKind.RATE_LIMITED),
    ],
)
def test_sdk_wrapped_http_errors_are_safe(upstream, status, kind):
    request = httpx.Request("GET", "https://example.test/mcp")
    response = httpx.Response(upstream, request=request)
    upstream_error = httpx.HTTPStatusError(
        "upstream private body", request=request, response=response
    )
    error = remote_error(ExceptionGroup("SDK", [upstream_error]))
    assert error.status_code == status
    assert error.reason == kind
    assert "private" not in error.detail


def test_structured_data_keeps_json_type_when_text_is_present():
    result = _result_payload(
        SimpleNamespace(
            content=[SimpleNamespace(type="text", text="Summary"), SimpleNamespace(type="image")],
            structuredContent={"count": 1},
        )
    )
    assert result["content"] == "Summary"
    assert result["structured"] == {"count": 1}
    assert result["omitted_types"] == ["image"]


def test_oversized_structured_data_is_omitted_as_a_whole():
    result = _result_payload(SimpleNamespace(content=[], structuredContent={"x": "a" * 22_000}))
    assert result["structured"] is None
    assert result["truncated"]
    assert result["content"] == ""


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (500, McpErrorKind.UNAVAILABLE),
        (503, McpErrorKind.UNAVAILABLE),
        (504, McpErrorKind.TIMEOUT),
        (418, McpErrorKind.PROTOCOL_ERROR),
    ],
)
def test_http_status_error_reasons_are_distinct(status, kind):
    request = httpx.Request("GET", "https://example.test/mcp")
    response = httpx.Response(status, request=request)
    error = remote_error(httpx.HTTPStatusError("private body", request=request, response=response))
    assert error.reason == kind
    assert "private" not in error.detail


def test_timeout_and_network_errors_keep_transport_semantics():
    request = httpx.Request("GET", "https://example.test/mcp")
    timeout = httpx.ReadTimeout("private", request=request)
    network = httpx.ConnectError("private", request=request)
    assert remote_error(timeout).reason == McpErrorKind.TIMEOUT
    assert remote_error(network).reason == McpErrorKind.UNAVAILABLE


@pytest.mark.asyncio
async def test_integration_audit_metadata_is_allowlisted_and_bounded():
    db = SimpleNamespace(add=Mock(), flush=AsyncMock())
    registry = IntegrationRegistry(db)

    await registry.audit(
        "tenant",
        "integration",
        "owner",
        "mcp.call_failed",
        {
            "operation_id": "operation-1",
            "reason": "timeout",
            "arguments": {"query": "private"},
            "result": "private result",
            "run_id": "r" * 200,
        },
    )

    event = db.add.call_args.args[0]
    assert event.metadata_json == {
        "operation_id": "operation-1",
        "reason": "timeout",
    }
