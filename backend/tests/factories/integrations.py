"""Factories for integration-backed test data."""

from datetime import UTC, datetime

from sqlalchemy import insert

from backend.core.config import settings
from backend.modules.capabilities.models import IntegrationDefinition, TenantIntegration
from backend.modules.identity.models import User
from backend.modules.integrations.service import IntegrationSecretCipher
from backend.modules.mcp.models import McpConnection
from backend.tests.fakes.mcp_server import CATALOG, SERVER


async def seed_mcp(database) -> None:
    await database.execute(
        insert(User), {"id": "owner", "email": "mcp@example.test", "password_hash": "x"}
    )
    await database.execute(
        insert(IntegrationDefinition).values(
            id="definition", key="mcp:test", name="test", provider="mcp"
        )
    )
    cipher = IntegrationSecretCipher(settings.AI_MCP_CREDENTIAL_KEY.get_secret_value())
    await database.execute(
        insert(TenantIntegration).values(
            id="integration",
            tenant_id="owner",
            installed_by_user_id="owner",
            integration_definition_id="definition",
            encrypted_credentials=cipher.encrypt({"bearer_token": "token"}),
            status="active",
            provider_account_id="manual-test-account",
        )
    )
    await database.execute(
        insert(McpConnection).values(
            id="connection",
            owner_id="owner",
            integration_id="integration",
            server_name="test",
            provider_account_id="manual-test-account",
            endpoint_hash=SERVER.endpoint_hash,
            catalog=CATALOG,
            approved=[],
            status="connected",
            discovered_at=datetime.now(UTC),
        )
    )
    await database.commit()
