import pytest
from unittest.mock import AsyncMock
from sqlalchemy import update
from backend.modules.mcp.models import McpConnection

from backend.modules.mcp import service as module
from backend.modules.mcp.service import McpService
from backend.tests.test_evaluation_run_item_migration import migrated_db
from backend.tests.test_mcp_service_p0 import CATALOG, SERVER, _seed, enable_mcp

__all__ = ["enable_mcp", "migrated_db"]
pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_health_probe_releases_transaction_and_returns_without_expired_io(
    migrated_db, monkeypatch
):
    _, db = migrated_db
    await _seed(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})

    async def discover(*_args, **_kwargs):
        assert not db.in_transaction()
        return CATALOG

    monkeypatch.setattr(module.client, "discover", discover)
    result = await McpService(db).test("owner", "connection")
    assert result.status == "connected"


async def test_disconnect_retains_connection_and_redacted_activity(migrated_db, monkeypatch):
    _, db = migrated_db
    await _seed(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})
    await McpService(db).disconnect("owner", "connection")
    row = await db.get(McpConnection, "connection")
    assert row is not None
    assert row.status == "revoked"
    assert row.approved == []


async def test_changed_descriptor_keeps_identity_but_requires_new_consent(migrated_db, monkeypatch):
    _, db = migrated_db
    await _seed(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})
    identifier = module.tool_id("connection", CATALOG[0])
    await db.execute(update(McpConnection).where(McpConnection.id == "connection").values(approved=[identifier]))
    await db.commit()
    changed = [{**CATALOG[0], "description":"changed description"}]
    monkeypatch.setattr(module.client, "discover", AsyncMock(return_value=changed))
    result = await McpService(db).discover("owner", "connection")
    assert result.tools[0].id == identifier
    assert result.tools[0].approved is False
    assert result.tools[0].version == 2
