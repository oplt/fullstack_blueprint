"""Persistent configuration and fail-closed revision behavior."""

import pytest
from backend.core.config import settings
from backend.modules.mcp.configuration import (
    effective_catalog,
    list_configurations,
    remove_configuration,
    save_configuration,
)
from backend.modules.mcp.models import McpServerConfiguration
from backend.modules.mcp.registry import Server
from backend.modules.mcp.schemas import ServerConfigurationWrite
from fastapi import HTTPException


@pytest.mark.asyncio
async def test_environment_cosmetic_override_and_reset_keep_identity(migrated_db, monkeypatch):
    _, db = migrated_db
    monkeypatch.setattr(settings, "AI_MCP_ALLOWED_HOSTS", ["tools.example.com"])
    env = Server(name="test", endpoint="https://tools.example.com/mcp", enabled=True)
    baseline = {env.name: env}
    saved = await save_configuration(
        db,
        baseline,
        env.name,
        ServerConfigurationWrite(endpoint=env.endpoint, enabled=True, display_name="Renamed"),
        None,
    )
    await db.commit()
    assert (await effective_catalog(db, baseline))[env.name].endpoint_hash == env.endpoint_hash
    await remove_configuration(db, baseline, env.name, saved.revision, reset_override=True)
    await db.commit()
    assert (await effective_catalog(db, baseline))[env.name].endpoint_hash == env.endpoint_hash


@pytest.mark.asyncio
async def test_invalid_override_is_visible_to_admin_and_unavailable_for_execution(migrated_db):
    _, db = migrated_db
    db.add(McpServerConfiguration(name="broken", revision="test-revision", configuration={}))
    await db.commit()
    [row] = await list_configurations(db, {})
    assert row.name == "broken"
    assert row.status == "invalid"
    assert "broken" not in await effective_catalog(db, {})


@pytest.mark.asyncio
async def test_override_and_disable_survive_fresh_catalog_reads(migrated_db, monkeypatch):
    _, db = migrated_db
    monkeypatch.setattr(settings, "AI_MCP_ALLOWED_HOSTS", ["tools.example.com"])
    env = Server(name="github", endpoint="https://tools.example.com/mcp", enabled=True, auth="none")
    payload = ServerConfigurationWrite(
        endpoint=env.endpoint, auth="none", enabled=True, read_only_tools=["search"]
    )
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
    assert (await effective_catalog(db, {env.name: env}))[
        env.name
    ].endpoint_hash != managed.endpoint_hash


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


@pytest.mark.asyncio
async def test_cosmetic_edits_preserve_authorization_but_reenable_does_not(
    migrated_db, monkeypatch
):
    _, db = migrated_db
    monkeypatch.setattr(settings, "AI_MCP_ALLOWED_HOSTS", ["tools.example.com"])
    payload = ServerConfigurationWrite(
        endpoint="https://tools.example.com/mcp",
        auth="none",
        enabled=True,
        expected_revision=None,
    )
    initial = await save_configuration(db, {}, "test", payload, None)
    await db.commit()
    fingerprint = (await effective_catalog(db, {}))["test"].endpoint_hash
    cosmetic = await save_configuration(
        db,
        {},
        "test",
        payload.model_copy(
            update={
                "display_name": "New title",
                "expected_revision": initial.revision,
            }
        ),
        None,
    )
    await db.commit()
    assert (await effective_catalog(db, {}))["test"].endpoint_hash == fingerprint
    disabled = await save_configuration(
        db,
        {},
        "test",
        payload.model_copy(
            update={
                "enabled": False,
                "expected_revision": cosmetic.revision,
            }
        ),
        None,
    )
    await db.commit()
    await save_configuration(
        db,
        {},
        "test",
        payload.model_copy(
            update={
                "expected_revision": disabled.revision,
            }
        ),
        None,
    )
    await db.commit()
    assert (await effective_catalog(db, {}))["test"].endpoint_hash != fingerprint


@pytest.mark.asyncio
async def test_removing_environment_override_requires_explicit_reset(migrated_db, monkeypatch):
    _, db = migrated_db
    monkeypatch.setattr(settings, "AI_MCP_ALLOWED_HOSTS", ["tools.example.com"])
    server = Server(name="test", endpoint="https://tools.example.com/mcp", enabled=True)
    payload = ServerConfigurationWrite(endpoint=server.endpoint, enabled=False)
    saved = await save_configuration(db, {"test": server}, "test", payload, None)
    await db.commit()
    with pytest.raises(HTTPException) as error:
        await remove_configuration(db, {"test": server}, "test", saved.revision)
    assert error.value.status_code == 409
    await db.rollback()
    assert "test" not in await effective_catalog(db, {"test": server})
    await remove_configuration(db, {"test": server}, "test", saved.revision, reset_override=True)
    await db.commit()
    assert "test" in await effective_catalog(db, {"test": server})
