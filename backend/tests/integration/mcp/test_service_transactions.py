"""Regression coverage for MCP service transaction and locking corrections."""

from unittest.mock import AsyncMock

import pytest
from backend.modules.mcp import service as mcp_service
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.schemas import CredentialUpdateRequest
from backend.modules.mcp.service import McpService
from backend.tests.fakes.mcp_server import CATALOG, SERVER
from backend.tests.fixtures.mcp import seed_mcp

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
