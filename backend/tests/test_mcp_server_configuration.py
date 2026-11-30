"""Persistent configuration and fail-closed revision behavior."""

import pytest
from fastapi import HTTPException

from backend.core.config import settings
from backend.modules.mcp.configuration import effective_catalog, save_configuration
from backend.modules.mcp.registry import Server
from backend.modules.mcp.schemas import ServerConfigurationWrite
from backend.tests.test_evaluation_run_item_migration import migrated_db

__all__ = ["migrated_db"]


@pytest.mark.asyncio
async def test_override_and_disable_survive_fresh_catalog_reads(migrated_db, monkeypatch):
    _, db = migrated_db
    monkeypatch.setattr(settings, "AI_MCP_ALLOWED_HOSTS", ["tools.example.com"])
    env = Server(name="github", endpoint="https://tools.example.com/mcp", enabled=True, auth="none")
    payload = ServerConfigurationWrite(endpoint=env.endpoint, auth="none", enabled=True, read_only_tools=["search"])
    first = await save_configuration(db, {env.name: env}, env.name, payload, None)
    await db.commit()
    managed = (await effective_catalog(db, {env.name: env}))[env.name]
    assert managed.endpoint_hash != env.endpoint_hash
    assert managed.read_only_tools == {"search"}
    disabled = payload.model_copy(update={"expected_revision": first.revision, "enabled": False})
    second = await save_configuration(db, {env.name: env}, env.name, disabled, None)
    await db.commit()
    assert env.name not in await effective_catalog(db, {env.name: env})
    reenable = payload.model_copy(update={"expected_revision": second.revision})
    await save_configuration(db, {env.name: env}, env.name, reenable, None)
    await db.commit()
    assert (await effective_catalog(db, {env.name: env}))[env.name].endpoint_hash != managed.endpoint_hash


@pytest.mark.asyncio
async def test_unapproved_host_and_stale_write_fail(migrated_db, monkeypatch):
    _, db = migrated_db
    monkeypatch.setattr(settings, "AI_MCP_ALLOWED_HOSTS", ["tools.example.com"])
    bad = ServerConfigurationWrite(endpoint="https://other.example.com/mcp", enabled=True)
    with pytest.raises(HTTPException) as error:
        await save_configuration(db, {}, "test", bad, None)
    assert error.value.status_code == 422
    good = bad.model_copy(update={"endpoint": "https://tools.example.com/mcp"})
    await save_configuration(db, {}, "test", good, None)
    await db.commit()
    with pytest.raises(HTTPException) as error:
        await save_configuration(db, {}, "test", good, None)
    assert error.value.status_code == 409
    await db.rollback()
