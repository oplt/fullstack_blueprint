"""The squashed baseline supports scoped, distinct MCP account identities."""

import pytest
from backend.modules.capabilities.models import TenantIntegration
from backend.modules.mcp.models import McpConnection
from backend.tests.factories.integrations import seed_mcp
from sqlalchemy import insert, text
from sqlalchemy.exc import IntegrityError

pytestmark = [pytest.mark.asyncio, pytest.mark.migration, pytest.mark.integration]


@pytest.mark.usefixtures("enable_mcp")
async def test_baseline_supports_multiple_accounts_of_same_server(migrated_db):
    _, db = migrated_db
    await seed_mcp(db)
    await db.execute(
        insert(TenantIntegration).values(
            id="second",
            tenant_id="owner",
            installed_by_user_id="owner",
            integration_definition_id="definition",
            provider_account_id="second",
            status="revoked",
        )
    )
    await db.execute(
        insert(McpConnection).values(
            id="second",
            owner_id="owner",
            integration_id="second",
            server_name="test",
            provider_account_id="second",
            endpoint_hash="test",
            status="revoked",
        )
    )
    await db.commit()
    assert await db.scalar(text("SELECT count(*) FROM mcp_connections")) == 2
    assert (
        await db.scalar(
            text(
                "SELECT count(*) FROM mcp_connections c JOIN tenant_integrations t "
                "ON t.id=c.integration_id WHERE c.provider_account_id=t.provider_account_id"
            )
        )
        == 2
    )
    with pytest.raises(IntegrityError):
        await db.execute(
            text(
                "UPDATE mcp_connections SET provider_account_id='manual-test-account' "
                "WHERE id='second'"
            )
        )
    await db.rollback()


@pytest.mark.usefixtures("enable_mcp")
async def test_baseline_enforces_mcp_owner_scope_and_account_identity(migrated_db):
    _, db = migrated_db
    await seed_mcp(db)
    with pytest.raises(IntegrityError):
        await db.execute(text("UPDATE mcp_connections SET owner_id=NULL"))
    await db.rollback()
    with pytest.raises(IntegrityError):
        await db.execute(text("UPDATE mcp_connections SET provider_account_id=NULL"))
    await db.rollback()
