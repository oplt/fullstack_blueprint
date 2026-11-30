"""Regression coverage for MCP service transaction and locking corrections."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr
from sqlalchemy import insert

from backend.core.config import settings
from backend.modules.capabilities.models import IntegrationDefinition, TenantIntegration
from backend.modules.identity.models import User
from backend.modules.integrations.service import IntegrationSecretCipher
from backend.modules.mcp import service as mcp_service
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.registry import Server
from backend.modules.mcp.schemas import CredentialUpdateRequest
from backend.modules.mcp.service import McpService
from backend.tests.test_evaluation_run_item_migration import migrated_db

__all__ = ["migrated_db"]
pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

SERVER = Server(name="test", endpoint="https://example.com/mcp", read_only_tools={"search"})
CATALOG = [
    {"name": "search", "description": "read", "schema": {"type": "object", "properties": {}}}
]


@pytest.fixture(autouse=True)
def enable_mcp(monkeypatch):
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "AI_MCP_ENABLED", True)
    monkeypatch.setattr(settings, "INTEGRATIONS_ENABLED", True)
    monkeypatch.setattr(settings, "AI_MCP_CREDENTIAL_KEY", SecretStr("x" * 48))


async def _seed(db):
    await db.execute(
        insert(User), {"id": "owner", "email": "mcp@example.test", "password_hash": "x"}
    )
    await db.execute(
        insert(IntegrationDefinition).values(
            id="definition", key="mcp:test", name="test", provider="mcp"
        )
    )
    cipher = IntegrationSecretCipher(settings.AI_MCP_CREDENTIAL_KEY.get_secret_value())
    await db.execute(
        insert(TenantIntegration).values(
            id="integration",
            tenant_id="owner",
            installed_by_user_id="owner",
            integration_definition_id="definition",
            encrypted_credentials=cipher.encrypt({"bearer_token": "token"}),
            status="active",
        )
    )
    await db.execute(
        insert(McpConnection).values(
            id="connection",
            owner_id="owner",
            integration_id="integration",
            server_name="test",
            endpoint_hash=SERVER.endpoint_hash,
            catalog=CATALOG,
            approved=[],
            status="connected",
            discovered_at=datetime.now(UTC),
        )
    )
    await db.commit()


async def test_rotate_credentials_does_not_access_expired_attributes(migrated_db, monkeypatch):
    _, db = migrated_db
    await _seed(db)
    monkeypatch.setattr(mcp_service, "servers", lambda: {"test": SERVER})
    monkeypatch.setattr(mcp_service.client, "discover", AsyncMock(return_value=CATALOG))
    result = await McpService(db).rotate_credentials(
        "owner",
        "connection",
        CredentialUpdateRequest(bearer_token="token-123456789"),  # noqa: S106
    )
    assert result.status == "connected"
    assert result.generation == 1


async def test_discover_updates_catalog_without_expired_access(migrated_db, monkeypatch):
    _, db = migrated_db
    await _seed(db)
    monkeypatch.setattr(mcp_service, "servers", lambda: {"test": SERVER})
    monkeypatch.setattr(mcp_service.client, "discover", AsyncMock(return_value=CATALOG))
    result = await McpService(db).discover("owner", "connection")
    assert result.status == "connected"


async def test_execute_releases_transaction_before_remote_call(migrated_db, monkeypatch):
    _, db = migrated_db
    await _seed(db)
    monkeypatch.setattr(mcp_service, "servers", lambda: {"test": SERVER})
    monkeypatch.setattr(mcp_service.client, "invoke", AsyncMock(return_value={"ok": True}))

    # Approve the single tool before executing.
    await db.execute(
        McpConnection.__table__.update()
        .where(McpConnection.id == "connection")
        .values(generation=1, approved=[])
    )
    identifier = mcp_service.tool_id("connection", CATALOG[0])
    await db.execute(
        McpConnection.__table__.update()
        .where(McpConnection.id == "connection")
        .values(approved=[identifier])
    )
    await db.commit()

    result = await McpService(db).execute("owner", "connection", identifier, {}, "run-1")
    assert result == {"ok": True}
    assert mcp_service.client.invoke.await_count == 1
