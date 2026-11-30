"""Real SDK initialization, discovery and calls against an isolated ASGI MCP server."""

from contextlib import asynccontextmanager

import httpx
import pytest
from backend.modules.mcp import client
from backend.modules.mcp.registry import Server, revision_catalog


@pytest.fixture
def protocol(monkeypatch):
    fastmcp = pytest.importorskip("mcp.server.fastmcp")
    security = pytest.importorskip("mcp.server.transport_security")
    server = fastmcp.FastMCP(
        "test",
        json_response=True,
        stateless_http=True,
        transport_security=security.TransportSecuritySettings(allowed_hosts=["localhost"]),
    )
    calls = []

    @server.tool()
    async def search(query: str) -> str:
        """Search test data."""
        calls.append(query)
        return f"Found {query}"

    app = server.streamable_http_app()

    def factory(headers=None, timeout=None, auth=None, **_kwargs):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            headers=headers,
            timeout=timeout,
            auth=auth,
            follow_redirects=False,
        )

    monkeypatch.setattr(client, "secure_http_client_factory", factory)
    config = Server(
        name="test", endpoint="https://localhost/mcp", auth="none", read_only_tools={"search"}
    )

    @asynccontextmanager
    async def lifespan():
        async with app.router.lifespan_context(app):
            yield config, calls

    return lifespan


@pytest.mark.asyncio
async def test_sdk_discovery_and_versioned_execution(protocol):
    async with protocol() as (server, calls):
        catalog = await client.discover(server, {})
        assert [item["name"] for item in catalog] == ["search"]
        approved = revision_catalog(catalog, [])[0]
        result = await client.invoke(server, {}, approved, {"query": "issues"})
    assert calls == ["issues"]
    assert result["content"] == "Found issues"
    assert result["untrusted"] is True
    assert result["truncated"] is False


@pytest.mark.asyncio
async def test_sdk_schema_change_blocks_dispatch(protocol):
    async with protocol() as (server, calls):
        catalog = await client.discover(server, {})
        with pytest.raises(ExceptionGroup) as error:
            await client.invoke(
                server, {}, {**catalog[0], "description": "obsolete"}, {"query": "issues"}
            )
    assert "MCP tool changed" in str(error.value.exceptions)
    assert calls == []


@pytest.mark.asyncio
async def test_administrator_review_discovers_unapproved_tools_without_invocation(protocol):
    async with protocol() as (server, calls):
        unapproved = server.model_copy(update={"read_only_tools": frozenset()})
        assert await client.discover(unapproved, {}) == []
        reviewed = await client.discover(unapproved, {}, review=True)
        assert [item["name"] for item in reviewed] == ["search"]
        assert calls == []
