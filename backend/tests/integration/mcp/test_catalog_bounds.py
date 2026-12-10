"""Catalog history does not starve active owner-scoped lookups."""

from unittest.mock import AsyncMock

import pytest
from backend.modules.capabilities.models import IntegrationDefinition, TenantIntegration
from backend.modules.mcp import service as module
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.registry import revision_catalog, tool_id, tool_revision_hash
from backend.modules.mcp.repository import McpRepository
from backend.modules.mcp.schemas import CredentialUpdateRequest
from backend.modules.mcp.service import McpService
from backend.tests.fakes.mcp_server import CATALOG, SERVER
from backend.tests.fixtures.mcp import seed_mcp
from fastapi import HTTPException
from sqlalchemy import insert, update

pytestmark = [pytest.mark.asyncio, pytest.mark.integration, pytest.mark.usefixtures("enable_mcp")]


async def test_active_catalog_and_archive_cursor_are_independent(migrated_db):
    _, db = migrated_db
    await seed_mcp(db)
    names = [f"old-{index}" for index in range(33)]
    await db.execute(
        insert(IntegrationDefinition),
        [{"id": name, "key": f"mcp:{name}", "name": name, "provider": "mcp"} for name in names],
    )
    await db.execute(
        insert(TenantIntegration),
        [
            {
                "id": name,
                "tenant_id": "owner",
                "installed_by_user_id": "owner",
                "integration_definition_id": name,
                "provider_account_id": name,
                "status": "revoked",
            }
            for name in names
        ],
    )
    await db.execute(
        insert(McpConnection),
        [
            {
                "id": name,
                "owner_id": "owner",
                "integration_id": name,
                "server_name": name,
                "provider_account_id": name,
                "endpoint_hash": "",
                "status": "revoked",
            }
            for name in names
        ],
    )
    await db.commit()
    repo = McpRepository(db)
    assert (await repo.list("owner", preferred=["test"]))[0].id == "connection"
    assert [row.id for row, _ in await repo.connected("owner", ["test", *names])] == ["connection"]
    assert await repo.connected("other", ["test"]) == []
    first = await repo.page("owner", archived=True, cursor=None, limit=20)
    second = await repo.page("owner", archived=True, cursor=first[-1].id, limit=20)
    assert len({row.id for row in first + second}) == 33
    assert await repo.page("other", archived=True, cursor=first[-1].id, limit=20) is None


async def test_health_after_removal_and_unchanged_discovery_preserve_revision(
    migrated_db, monkeypatch
):
    _, db = migrated_db
    await seed_mcp(db)
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})
    svc = McpService(db)
    identifier = tool_id("connection", CATALOG[0])
    initial = await svc.consent("owner", "connection", [identifier], 0)
    fingerprint = tool_revision_hash(CATALOG[0], SERVER.endpoint_hash)
    monkeypatch.setattr(module.client, "discover", AsyncMock(return_value=CATALOG))
    unchanged = await svc.discover("owner", "connection")
    stable = await svc.discover("owner", "connection")
    assert stable.generation == unchanged.generation
    assert stable.tools[0].approved
    monkeypatch.setattr(module.client, "discover", AsyncMock(return_value=[]))
    removed = await svc.discover("owner", "connection")
    history = list((await svc.repo.get("owner", "connection")).catalog)
    assert history[0]["removed"]
    assert "schema" not in history[0] and "description" not in history[0]
    healthy = await svc.test("owner", "connection")
    assert healthy.status == "connected"
    assert healthy.generation == removed.generation
    stable = await svc.discover("owner", "connection")
    assert stable.generation == removed.generation
    assert (await svc.repo.get("owner", "connection")).catalog == history
    monkeypatch.setattr(module.client, "discover", AsyncMock(return_value=CATALOG))
    returned = await svc.discover("owner", "connection")
    assert returned.tools[0].version > initial.tools[0].version
    assert not returned.tools[0].approved
    await svc.consent("owner", "connection", [identifier], returned.generation)
    invoke = AsyncMock()
    monkeypatch.setattr(module.client, "invoke", invoke)
    with pytest.raises(HTTPException) as exc:
        await svc.execute(
            "owner",
            "connection",
            identifier,
            {},
            "old-workflow",
            expected_descriptor_hash=fingerprint,
        )
    assert exc.value.status_code == 409
    invoke.assert_not_awaited()


@pytest.mark.parametrize("operation", ["discover", "rotate_credentials"])
async def test_catalog_overflow_preserves_consent_credentials_and_generation(
    migrated_db, monkeypatch, operation
):
    _, db = migrated_db
    await seed_mcp(db)
    history = revision_catalog([{**CATALOG[0], "name": f"old_{index}"} for index in range(63)], [])
    history = revision_catalog(CATALOG, history)
    identifier = tool_id("connection", CATALOG[0])
    await db.execute(update(McpConnection).values(catalog=history, approved=[identifier]))
    await db.commit()
    encrypted = (await db.get(TenantIntegration, "integration")).encrypted_credentials
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})
    monkeypatch.setattr(
        module.client, "discover", AsyncMock(return_value=[{**CATALOG[0], "name": "new_tool"}])
    )
    svc = McpService(db)
    args = ("owner", "connection")
    if operation == "rotate_credentials":
        args += (CredentialUpdateRequest(bearer_token="replacement"),)  # noqa: S106
    with pytest.raises(HTTPException) as exc:
        await getattr(svc, operation)(*args)
    assert exc.value.status_code == 409
    assert (await db.get(TenantIntegration, "integration")).encrypted_credentials == encrypted
    row = await svc.repo.get("owner", "connection")
    assert row.catalog == history
    assert row.approved == [identifier]
    assert row.generation == 0
    await db.rollback()
    row = await svc.repo.get("owner", "connection")
    assert row.catalog == history and row.approved == [identifier]
