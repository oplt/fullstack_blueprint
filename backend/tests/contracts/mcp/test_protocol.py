"""Real SDK initialization, discovery and calls against an isolated ASGI MCP server."""

import asyncio
import importlib.metadata
from contextlib import asynccontextmanager

import httpx
import pytest
from backend.modules.mcp import client
from backend.modules.mcp.errors import McpErrorKind, remote_error
from backend.modules.mcp.registry import Server, revision_catalog
from fastapi import HTTPException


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
async def test_sdk_discovery_and_versioned_execution(protocol, monkeypatch):
    from mcp import ClientSession  # noqa: PLC0415

    sent = []
    original = ClientSession.call_tool

    async def call_tool(session, name, arguments=None, **kwargs):
        sent.append(dict(arguments or {}))
        return await original(session, name, arguments=arguments, **kwargs)

    monkeypatch.setattr(ClientSession, "call_tool", call_tool)
    async with protocol() as (server, calls):
        catalog = await client.discover(server, {})
        assert [item["name"] for item in catalog] == ["search"]
        approved = revision_catalog(catalog, [])[0]
        guarded = []

        async def before_dispatch():
            assert calls == []
            guarded.append(True)

        result = await client.invoke(
            server,
            {},
            approved,
            {"query": "issues"},
            before_dispatch=before_dispatch,
            idempotency_key="local-ledger-only",
        )
    assert guarded == [True]
    assert calls == ["issues"]
    assert sent == [{"query": "issues"}]
    assert result["content"] == "Found issues"
    assert result["untrusted"] is True
    assert result["truncated"] is False


@pytest.mark.asyncio
async def test_sdk_schema_change_blocks_dispatch(protocol):
    async with protocol() as (server, calls):
        catalog = await client.discover(server, {})
        with pytest.raises(ExceptionGroup) as error:
            await client.invoke(
                server,
                {},
                {**catalog[0], "description": "obsolete"},
                {"query": "issues"},
                before_dispatch=before_dispatch,
            )
    assert remote_error(error.value).reason == McpErrorKind.STALE_CATALOG
    assert calls == []


@pytest.mark.asyncio
async def test_dispatch_guard_preserves_authorization_error_and_never_calls_remote(protocol):
    async with protocol() as (server, calls):
        approved = (await client.discover(server, {}))[0]

        async def revoke():
            raise HTTPException(403, "Approval revoked")

        with pytest.raises(HTTPException) as error:
            await client.invoke(server, {}, approved, {"query": "secret"}, before_dispatch=revoke)
    assert error.value.status_code == 403
    assert calls == []


@pytest.mark.asyncio
async def test_arguments_changed_during_dispatch_guard_are_rejected(protocol):
    async with protocol() as (server, calls):
        approved = (await client.discover(server, {}))[0]
        arguments = {"query": "safe"}

        async def change_arguments():
            arguments["query"] = float("nan")

        with pytest.raises(ExceptionGroup) as error:
            await client.invoke(
                server,
                {},
                approved,
                arguments,
                before_dispatch=change_arguments,
            )
    assert remote_error(error.value).reason == McpErrorKind.INVALID_ARGUMENTS
    assert calls == []


@pytest.mark.asyncio
async def test_queued_admission_denial_prevents_transport(monkeypatch, protocol):
    async with protocol() as (server, calls):
        approved = (await client.discover(server, {}))[0]
        limit = asyncio.Semaphore(0)
        monkeypatch.setattr(client, "_concurrency_limit", lambda: limit)

        def unexpected_transport(**_kwargs):
            pytest.fail("Credentials must not enter the transport")

        monkeypatch.setattr(client, "secure_http_client_factory", unexpected_transport)
        revoked = False

        async def admit():
            assert revoked
            raise HTTPException(403, "Approval revoked while queued")

        task = asyncio.create_task(
            client.invoke(
                server,
                {},
                approved,
                {"query": "issues"},
                before_session=admit,
                before_dispatch=before_dispatch,
            )
        )
        await asyncio.sleep(0)
        assert not task.done()
        revoked = True
        limit.release()
        with pytest.raises(HTTPException, match="Approval revoked while queued"):
            await task
    assert calls == []


@pytest.mark.asyncio
async def test_guard_cancellation_never_calls_remote(protocol):
    async with protocol() as (server, calls):
        approved = (await client.discover(server, {}))[0]

        async def cancel():
            raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await client.invoke(server, {}, approved, {"query": "secret"}, before_dispatch=cancel)
    assert calls == []


async def before_dispatch():
    pass


@pytest.mark.asyncio
async def test_administrator_review_discovers_unapproved_tools_without_invocation(protocol):
    async with protocol() as (server, calls):
        unapproved = server.model_copy(update={"read_only_tools": frozenset()})
        assert await client.discover(unapproved, {}) == []
        reviewed = await client.discover(unapproved, {}, review=True)
        assert [item["name"] for item in reviewed] == ["search"]
        assert calls == []


@pytest.mark.asyncio
async def test_installed_sdk_has_expected_streamable_http_contract(protocol):
    async with protocol() as (server, calls):
        catalog = await client.discover(server, {})
        assert catalog
        assert importlib.metadata.version("mcp")
    assert calls == []
