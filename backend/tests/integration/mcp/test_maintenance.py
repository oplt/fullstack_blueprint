"""Owner-scoped credential maintenance with the remote capability disabled."""

import pytest
from backend.core.config import settings
from backend.modules.capabilities.models import TenantIntegration
from backend.modules.integrations.credentials import IntegrationSecretCipher
from backend.modules.mcp import service as module
from backend.modules.mcp.service import McpService
from backend.tests.fixtures.mcp import seed_mcp
from pydantic import SecretStr


@pytest.mark.asyncio
@pytest.mark.usefixtures("enable_mcp")
async def test_rewrap_is_idempotent_and_disabled_mcp_can_revoke(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_mcp(db)
    old = IntegrationSecretCipher("o" * 48)
    old_credentials = {"bearer_token": "fixture-value"}
    integration = await db.get(TenantIntegration, "integration")
    integration.encrypted_credentials = old.encrypt(old_credentials)
    await db.commit()
    monkeypatch.setattr(settings, "AI_MCP_ENABLED", False)
    monkeypatch.setattr(settings, "AI_ENABLED", False)
    monkeypatch.setattr(
        settings, "INTEGRATION_CREDENTIAL_PREVIOUS_KEYS_JSON", SecretStr('["' + "o" * 48 + '"]')
    )
    service = McpService(db)
    assert await service.integrations().rewrap_credentials(
        tenant_id="owner", integration_id="integration"
    )
    await db.commit()
    assert not await service.integrations().rewrap_credentials(
        tenant_id="owner", integration_id="integration"
    )
    await db.refresh(integration)
    assert (
        module.mcp_credential_cipher().decrypt(integration.encrypted_credentials) == old_credentials
    )
    assert module.mcp_credential_cipher().uses_active_key(integration.encrypted_credentials)
    await db.rollback()
    await service.disconnect("owner", "connection")
    await db.refresh(integration)
    assert integration.status == "revoked"
    assert integration.encrypted_credentials is None
