"""Upgrade an existing empty-epoch override without moving its authorization identity."""

import asyncio

import pytest
from backend.modules.mcp.models import McpServerConfiguration
from backend.modules.mcp.registry import ManagedServer, Server, digest
from sqlalchemy import select

from alembic import command


@pytest.mark.asyncio
@pytest.mark.parametrize("migrated_db", ["0035"], indirect=True)
async def test_mcp_upgrade_preserves_legacy_fingerprint(migrated_db):
    config, db = migrated_db
    server = Server(name="example", endpoint="https://tools.example.test/mcp", enabled=True)
    configuration = server.model_dump(mode="json", exclude={"name"})
    configuration["authorization_revision"] = ""
    db.add(McpServerConfiguration(name=server.name, configuration=configuration, revision="old"))
    await db.commit()
    await asyncio.to_thread(command.upgrade, config, "0036")
    stored = await db.scalar(select(McpServerConfiguration.configuration))
    migrated_server = ManagedServer.model_validate(
        {**stored, "name": server.name, "revision": "old"}
    )
    assert migrated_server.endpoint_hash == digest(
        {"configuration": server.endpoint_hash, "revision": ""}
    )
