"""Upgrade an existing empty-epoch override without moving its authorization identity."""

import asyncio

import pytest
from backend.modules.mcp.models import McpServerConfiguration
from backend.modules.mcp.registry import ManagedServer, Server, digest
from sqlalchemy import select

from alembic import command


@pytest.mark.asyncio
async def test_baseline_preserves_explicit_legacy_fingerprint(migrated_db):
    config, db = migrated_db
    server = Server(name="example", endpoint="https://tools.example.test/mcp", enabled=True)
    configuration = server.model_dump(mode="json", exclude={"name"})
    configuration["authorization_revision"] = ""
    configuration["legacy_empty_epoch"] = True
    db.add(McpServerConfiguration(name=server.name, configuration=configuration, revision="old"))
    await db.commit()
    await asyncio.to_thread(command.upgrade, config, "head")
    stored = await db.scalar(select(McpServerConfiguration.configuration))
    migrated_server = ManagedServer.model_validate(
        {**stored, "name": server.name, "revision": "old"}
    )
    assert migrated_server.endpoint_hash == digest(
        {"configuration": server.endpoint_hash, "revision": ""}
    )
