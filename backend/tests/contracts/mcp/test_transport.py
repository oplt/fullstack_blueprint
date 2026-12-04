from unittest.mock import AsyncMock

import httpx
import pytest
from backend.core import safe_http
from backend.core.http_response_limits import ResponseBudget


@pytest.mark.asyncio
async def test_connection_credentials_cannot_reach_another_allowlisted_origin(monkeypatch):
    lookup = AsyncMock(return_value=("93.184.216.34",))
    monkeypatch.setattr(safe_http, "resolve_public_ips", lookup)
    transport = safe_http.PinnedHttpsTransport(
        allowed_hosts={"one.example", "two.example"},
        allowed_origin="https://one.example/mcp",
        max_response_bytes=128,
    )
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(safe_http.UnsafeTargetError):
            await client.get("https://two.example/mcp", headers={"Authorization": "Bearer private"})
    lookup.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body,encoding", [(b"x" * 129, None), (b"compressed", "gzip"), (b"[" * 65 + b"]" * 65, None)]
)
async def test_oversized_compressed_or_deep_responses_are_rejected(monkeypatch, body, encoding):
    monkeypatch.setattr(safe_http, "resolve_public_ips", AsyncMock(return_value=("93.184.216.34",)))
    transport = safe_http.PinnedHttpsTransport(
        allowed_hosts={"one.example"},
        allowed_origin="https://one.example/mcp",
        max_response_bytes=256 if len(body) == 130 else 128,
    )
    await transport.transport.aclose()
    response = httpx.Response(
        200,
        stream=httpx.ByteStream(body),
        headers={"Content-Encoding": encoding} if encoding else {},
    )
    transport.transport = httpx.MockTransport(lambda _request: response)
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(ValueError):
            await client.get("https://one.example/mcp")


@pytest.mark.asyncio
async def test_response_budget_accumulates_across_requests(monkeypatch):
    resolve = AsyncMock(return_value=("93.184.216.34",))
    monkeypatch.setattr(safe_http, "resolve_public_ips", resolve)
    transport = safe_http.PinnedHttpsTransport(
        allowed_hosts={"one.example"}, max_response_bytes=128, response_budget=ResponseBudget(16)
    )
    await transport.transport.aclose()
    transport.transport = httpx.MockTransport(
        lambda _request: httpx.Response(200, stream=httpx.ByteStream(b"0123456789"))
    )
    async with httpx.AsyncClient(transport=transport) as client:
        assert (await client.get("https://one.example/mcp")).content == b"0123456789"
        with pytest.raises(ValueError, match="aggregate byte limit"):
            await client.get("https://one.example/mcp")


@pytest.mark.asyncio
async def test_request_budget_applies_before_dns_resolution(monkeypatch):
    resolve = AsyncMock()
    monkeypatch.setattr(safe_http, "resolve_public_ips", resolve)
    transport = safe_http.PinnedHttpsTransport(allowed_hosts={"one.example"}, max_request_bytes=16)
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(safe_http.UnsafeTargetError, match="request violates"):
            await client.post("https://one.example/mcp", content=b"a" * 17)
    resolve.assert_not_awaited()
