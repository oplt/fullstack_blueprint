"""Regression coverage for MCP service transaction and locking corrections."""

from unittest.mock import AsyncMock

import pytest
from backend.modules.capabilities.models import IntegrationAuditEvent
from backend.modules.mcp import service as mcp_service
from backend.modules.mcp.errors import McpErrorKind, McpFailure
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.schemas import CredentialUpdateRequest
from backend.modules.mcp.service import McpService
from backend.tests.fakes.mcp_server import CATALOG, SERVER
from backend.tests.fixtures.mcp import seed_mcp
from fastapi import HTTPException
from sqlalchemy import select

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.integration,
    pytest.mark.usefixtures("enable_mcp"),
]


async def test_rotate_credentials_does_not_access_expired_attributes(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(mcp_service, "servers", lambda: {"test": SERVER})
    monkeypatch.setattr(mcp_service.client, "discover", AsyncMock(return_value=CATALOG))
    result = await McpService(db).rotate_credentials(
        "owner",
        "connection",
        CredentialUpdateRequest(bearer_token="token-123456789"),  # noqa: S106
    )
    assert result.status == "connected"
    assert result.generation == 1


async def test_discover_updates_catalog_without_expired_access(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(mcp_service, "servers", lambda: {"test": SERVER})
    monkeypatch.setattr(mcp_service.client, "discover", AsyncMock(return_value=CATALOG))
    result = await McpService(db).discover("owner", "connection")
    assert result.status == "connected"


async def test_execute_releases_transaction_before_remote_call(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(mcp_service, "servers", lambda: {"test": SERVER})
    monkeypatch.setattr(mcp_service.client, "invoke", AsyncMock(return_value={"ok": True}))

    # Approve the single tool before executing.
    await db.execute(
        McpConnection.__table__.update()
        .where(McpConnection.id == "connection")
        .values(generation=1, approved=[])
    )
    identifier = mcp_service.tool_id("connection", CATALOG[0])
    await db.execute(
        McpConnection.__table__.update()
        .where(McpConnection.id == "connection")
        .values(approved=[identifier])
    )
    await db.commit()

    result = await McpService(db).execute("owner", "connection", identifier, {}, "run-1")
    assert result == {"ok": True}
    assert mcp_service.client.invoke.await_count == 1


@pytest.mark.parametrize("method", ["discover", "test"])
@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("kind", list(McpErrorKind))
async def test_health_failures_never_fall_into_success(
    migrated_db, monkeypatch, method, wrapped, kind
):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(mcp_service, "servers", lambda: {"test": SERVER})
    error = McpFailure(kind)
    if wrapped:
        error = ExceptionGroup("SDK", [error])
    monkeypatch.setattr(mcp_service.client, "discover", AsyncMock(side_effect=error))
    with pytest.raises(McpFailure) as exc:
        await getattr(McpService(db), method)("owner", "connection")
    assert exc.value.reason == kind
    if kind == McpErrorKind.RATE_LIMITED:
        assert exc.value.headers["Retry-After"] == "1"
    row = await db.get(McpConnection, "connection")
    assert row.status == (
        "connected"
        if kind in {McpErrorKind.RATE_LIMITED, McpErrorKind.UNAVAILABLE}
        else "unhealthy"
    )


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("kind", list(McpErrorKind))
async def test_every_remote_call_failure_has_one_terminal_audit(
    migrated_db, monkeypatch, wrapped, kind
):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(mcp_service, "servers", lambda: {"test": SERVER})
    identifier = mcp_service.tool_id("connection", CATALOG[0])
    await db.execute(McpConnection.__table__.update().values(approved=[identifier]))
    await db.commit()

    async def invoke(*_args, before_session, before_dispatch, on_dispatch, **_kwargs):
        await before_session()
        await before_dispatch()
        await on_dispatch()
        error = McpFailure(kind)
        raise ExceptionGroup("SDK", [error]) if wrapped else error

    monkeypatch.setattr(mcp_service.client, "invoke", invoke)
    with pytest.raises(McpFailure) as exc:
        await McpService(db).execute("owner", "connection", identifier, {}, "run")
    assert exc.value.reason == kind
    actions = list(await db.scalars(select(IntegrationAuditEvent.action)))
    assert actions.count("mcp.call_attempt") == 1
    expected = (
        "mcp.call_dispatch_unknown"
        if kind in {McpErrorKind.TIMEOUT, McpErrorKind.UNAVAILABLE, McpErrorKind.PROTOCOL_ERROR}
        else "mcp.call_failed"
    )
    assert actions.count(expected) == 1
    assert (
        sum(action in {"mcp.call_failed", "mcp.call_dispatch_unknown"} for action in actions) == 1
    )
    assert "mcp.call_succeeded" not in actions


@pytest.mark.parametrize("method", ["discover", "test", "rotate_credentials"])
async def test_endpoint_change_while_queued_blocks_remote_session(migrated_db, monkeypatch, method):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(mcp_service, "servers", lambda: {"test": SERVER})

    async def discover(*_args, before_session, **_kwargs):
        monkeypatch.setattr(mcp_service, "servers", dict)
        await before_session()
        pytest.fail("stale endpoint passed admission guard")

    monkeypatch.setattr(mcp_service.client, "discover", discover)
    args = ("owner", "connection")
    if method == "rotate_credentials":
        args += (CredentialUpdateRequest(bearer_token="replacement"),)  # noqa: S106
    with pytest.raises(HTTPException) as exc:
        await getattr(McpService(db), method)(*args)
    assert exc.value.status_code == 409
    row = await db.get(McpConnection, "connection")
    assert row.status == "connected"


@pytest.mark.parametrize("method", ["discover", "test"])
@pytest.mark.parametrize("status", [403, 409])
@pytest.mark.parametrize("wrapped", [False, True])
async def test_authorization_failure_does_not_change_health(
    migrated_db, monkeypatch, method, status, wrapped
):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(mcp_service, "servers", lambda: {"test": SERVER})
    error = HTTPException(status, "Guard rejected")
    if wrapped:
        error = ExceptionGroup("SDK", [error])
    monkeypatch.setattr(mcp_service.client, "discover", AsyncMock(side_effect=error))
    with pytest.raises(HTTPException) as exc:
        await getattr(McpService(db), method)("owner", "connection")
    assert exc.value.status_code == status
    assert (await db.get(McpConnection, "connection")).status == "connected"
