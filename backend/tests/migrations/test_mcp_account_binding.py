import asyncio

import pytest
from sqlalchemy import text

from alembic import command


@pytest.mark.asyncio
@pytest.mark.parametrize("migrated_db", ["0051"], indirect=True)
async def test_legacy_mcp_bindings_upgrade_and_safe_downgrade(migrated_db):
    config, db = migrated_db
    for sql in (
        "INSERT INTO users "
        "(id,email,password_hash,is_active,is_verified,is_admin,mfa_enabled,created_at) "
        "VALUES ('owner','owner@example.test','test',true,true,false,false,now())",
        "INSERT INTO integration_definitions (id,key,name,provider,enabled,required_scopes_json,"
        "allowed_hosts_json,created_at) VALUES "
        "('d','mcp:test','Test','mcp',true,'[]','[]',now())",
        "INSERT INTO tenant_integrations (id,tenant_id,installed_by_user_id,"
        "integration_definition_id,status,health_status,granted_scopes_json,created_at,updated_at) "
        "VALUES ('i','owner','owner','d','revoked','unknown','[]',now(),now())",
        "INSERT INTO mcp_connections (id,owner_id,integration_id,server_name,endpoint_hash,"
        "catalog,approved,status,created_at) "
        "VALUES ('c','owner','i','test','hash','[]','[]','revoked',now())",
    ):
        await db.execute(text(sql))
    await db.commit()
    await asyncio.to_thread(command.upgrade, config, "head")

    row = (
        await db.execute(
            text(
                "SELECT c.provider_account_id = t.provider_account_id FROM mcp_connections c "
                "JOIN tenant_integrations t ON t.id = c.integration_id"
            )
        )
    ).scalar_one()
    assert row is True
    nullable = await db.scalar(
        text(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name='mcp_connections' AND column_name='owner_id'"
        )
    )
    assert nullable == "YES"
    await db.rollback()
    await asyncio.to_thread(command.downgrade, config, "0055")
    await asyncio.to_thread(command.upgrade, config, "head")


@pytest.mark.asyncio
@pytest.mark.usefixtures("enable_mcp")
@pytest.mark.parametrize("migrated_db", ["0055"], indirect=True)
async def test_repair_refuses_non_null_account_identity_mismatch(migrated_db):
    from backend.tests.factories.integrations import seed_mcp  # noqa: PLC0415

    config, db = migrated_db
    await seed_mcp(db)
    await db.execute(
        text(
            "UPDATE tenant_integrations SET provider_account_id='conflicting' "
            "WHERE id='integration'"
        )
    )
    await db.commit()
    with pytest.raises(RuntimeError, match="binding conflict"):
        await asyncio.to_thread(command.upgrade, config, "head")
    assert (
        await db.scalar(
            text("SELECT provider_account_id FROM tenant_integrations WHERE id='integration'")
        )
        == "conflicting"
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("enable_mcp")
async def test_downgrade_refuses_multiple_accounts_without_modifying_schema(migrated_db):
    from backend.modules.capabilities.models import TenantIntegration  # noqa: PLC0415
    from backend.modules.mcp.models import McpConnection  # noqa: PLC0415
    from backend.tests.factories.integrations import seed_mcp  # noqa: PLC0415

    config, db = migrated_db
    await seed_mcp(db)
    db.add(
        TenantIntegration(
            id="second",
            tenant_id="owner",
            installed_by_user_id="owner",
            integration_definition_id="definition",
            provider_account_id="second",
            status="revoked",
        )
    )
    await db.flush()
    db.add(
        McpConnection(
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
    with pytest.raises(RuntimeError, match="cannot be downgraded safely"):
        await asyncio.to_thread(command.downgrade, config, "0055")
    assert await db.scalar(text("SELECT count(*) FROM mcp_connections")) == 2
    assert await db.scalar(text("SELECT version_num FROM alembic_version")) == "0056"
