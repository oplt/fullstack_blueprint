"""Detect model/default drift against both fresh and upgraded PostgreSQL schemas."""

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import insert, text

from alembic import command
from backend.modules.capabilities.models import IntegrationDefinition, TenantIntegration
from backend.modules.identity.models import User
from backend.modules.mcp.models import McpConnection
from backend.tests.test_evaluation_run_item_migration import migrated_db

__all__ = ["migrated_db"]
pytestmark = [pytest.mark.asyncio, pytest.mark.migration, pytest.mark.integration]


async def test_mcp_defaults_match_fresh_and_upgraded_schema(migrated_db):
    config, session = migrated_db
    await asyncio.to_thread(command.check, config)
    await session.execute(
        insert(User), {"id": "owner", "email": "mcp@example.test", "password_hash": "x"}
    )
    await session.execute(
        insert(IntegrationDefinition).values(id="definition", key="mcp", name="MCP", provider="mcp")
    )
    await session.execute(
        insert(TenantIntegration).values(
            id="integration",
            tenant_id="owner",
            installed_by_user_id="owner",
            integration_definition_id="definition",
        )
    )
    await session.execute(
        insert(McpConnection).values(
            id="connection",
            owner_id="owner",
            integration_id="integration",
            server_name="test",
            endpoint_hash="hash",
            discovered_at=datetime.now(UTC),
        )
    )
    await session.commit()
    await session.close()
    await asyncio.to_thread(command.downgrade, config, "0015")
    await asyncio.to_thread(command.upgrade, config, "head")
    await asyncio.to_thread(command.check, config)
    row = (
        await session.execute(
            text("SELECT status, generation FROM mcp_connections WHERE id = 'connection'")
        )
    ).one()
    assert tuple(row) == ("connected", 0)
