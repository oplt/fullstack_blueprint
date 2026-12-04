from types import SimpleNamespace

import httpx
import pytest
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
