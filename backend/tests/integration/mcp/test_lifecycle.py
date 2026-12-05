from unittest.mock import AsyncMock

import pytest
from backend.modules.capabilities.models import TenantIntegration
from backend.modules.mcp import service as module
from backend.modules.mcp.errors import McpErrorKind, McpFailure
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.schemas import ConnectRequest
from backend.modules.mcp.service import McpService
from backend.tests.fakes.mcp_server import CATALOG, SERVER
from backend.tests.fixtures.mcp import seed_mcp
from fastapi import HTTPException
from sqlalchemy import update

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.integration,
    pytest.mark.usefixtures("enable_mcp"),
]


async def test_health_probe_releases_transaction_and_returns_without_expired_io(
    migrated_db, monkeypatch
):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})

    async def discover(*_args, **_kwargs):
        assert not db.in_transaction()
        return CATALOG

    monkeypatch.setattr(module.client, "discover", discover)
    result = await McpService(db).test("owner", "connection")
    assert result.status == "connected"


async def test_disconnect_retains_connection_and_redacted_activity(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})
    await McpService(db).disconnect("owner", "connection")
    row = await db.get(McpConnection, "connection")
    assert row is not None
    assert row.status == "revoked"
    assert row.approved == []
    integration = await db.get(TenantIntegration, "integration")
    assert integration.status == "revoked"
    assert not integration.encrypted_credentials
    events = await McpService(db).repo.activity("owner", "integration")
    assert any(event.action == "revoked" for event in events)
    with pytest.raises(HTTPException, match="revoked"):
        await McpService(db).test("owner", "connection")


async def test_reconnect_reuses_revoked_connection_with_new_consent(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})
    await McpService(db).disconnect("owner", "connection")

    async def discover(*_args, **_kwargs):
        assert not db.in_transaction()
        return CATALOG

    monkeypatch.setattr(module.client, "discover", discover)
    # Simulate the transaction opened by the route's capability dependency.
    await db.get(TenantIntegration, "integration")
    result = await McpService(db).connect(
        "owner",
        ConnectRequest(server_name="test", bearer_token="replacement-token"),  # noqa: S106
    )
    assert result.id == "connection"
    assert result.status == "connected"
    assert result.generation == 2
    assert not any(tool.approved for tool in result.tools)


async def test_changed_descriptor_keeps_identity_but_requires_new_consent(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})
    identifier = module.tool_id("connection", CATALOG[0])
    await db.execute(
        update(McpConnection).where(McpConnection.id == "connection").values(approved=[identifier])
    )
    await db.commit()
    changed = [{**CATALOG[0], "description": "changed description"}]
    monkeypatch.setattr(module.client, "discover", AsyncMock(return_value=changed))
    result = await McpService(db).discover("owner", "connection")
    assert result.tools[0].id == identifier
    assert result.tools[0].approved is False
    assert result.tools[0].version == 2


async def test_test_discovery_reports_stale_without_renewing_consent(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})
    identifier = module.tool_id("connection", CATALOG[0])
    await db.execute(
        update(McpConnection).where(McpConnection.id == "connection").values(approved=[identifier])
    )
    await db.commit()
    changed = [{**CATALOG[0], "description": "changed remotely"}]
    monkeypatch.setattr(module.client, "discover", AsyncMock(return_value=changed))

    result = await McpService(db).test("owner", "connection")

    assert result.status == "unhealthy"
    assert result.error_code == "stale_catalog"
    assert not result.tools[0].approved
    row = await db.get(McpConnection, "connection")
    assert row.generation == 1


async def test_auth_required_is_reconnect_state_not_consent_revocation(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})
    identifier = module.tool_id("connection", CATALOG[0])
    await db.execute(
        update(McpConnection).where(McpConnection.id == "connection").values(
            approved=[identifier], status="connected", generation=3
        )
    )
    await db.commit()
    monkeypatch.setattr(
        module.client,
        "discover",
        AsyncMock(side_effect=McpFailure(McpErrorKind.AUTH_REQUIRED)),
    )

    with pytest.raises(McpFailure) as error:
        await McpService(db).test("owner", "connection")

    assert error.value.reason == McpErrorKind.AUTH_REQUIRED
    row = await db.get(McpConnection, "connection")
    assert row.status == "unhealthy"
    assert row.error_code == "auth_required"
    assert row.approved == [identifier]
    assert row.generation == 3


async def test_temporary_test_failures_keep_last_healthy_state(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})
    monkeypatch.setattr(
        module.client,
        "discover",
        AsyncMock(side_effect=McpFailure(McpErrorKind.RATE_LIMITED)),
    )

    with pytest.raises(McpFailure) as error:
        await McpService(db).test("owner", "connection")

    assert error.value.reason == McpErrorKind.RATE_LIMITED
    row = await db.get(McpConnection, "connection")
    assert row.status == "connected"
    assert row.error_code is None
