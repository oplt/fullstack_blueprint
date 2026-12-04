"""Catalog history does not starve active owner-scoped lookups."""

import pytest
from backend.modules.capabilities.models import IntegrationDefinition, TenantIntegration
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.repository import McpRepository
from backend.tests.fixtures.mcp import seed_mcp
from sqlalchemy import insert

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
