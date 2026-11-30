import hashlib
import hmac
import secrets
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.messaging.adapters import get_adapter
from backend.modules.messaging.installations import (
    _credentials_from_payload,
    _credentials_payload,
    installation_credentials,
    installation_credentials_by_link,
)
from backend.modules.messaging.models import MessagingInstallation, MessagingLink
from backend.modules.messaging.providers import ProviderCredentials


def test_provider_authentication_and_capabilities():
    credentials = ProviderCredentials(
        telegram_webhook_secret=secrets.token_urlsafe(24),
        whatsapp_app_secret=secrets.token_urlsafe(24),
    )
    telegram = get_adapter("telegram")
    whatsapp = get_adapter("whatsapp")
    assert telegram.authenticate(b"payload", credentials.telegram_webhook_secret, credentials)
    assert not telegram.authenticate(b"payload", "wrong", credentials)
    signature = (
        "sha256="
        + hmac.new(credentials.whatsapp_app_secret.encode(), b"payload", hashlib.sha256).hexdigest()
    )
    assert whatsapp.authenticate(b"payload", signature, credentials)
    assert not whatsapp.authenticate(b"different", signature, credentials)
    assert telegram.setup is not None
    assert whatsapp.setup is None
    assert not telegram.supports_receipts
    assert whatsapp.supports_receipts


def test_registry_fails_closed_for_unknown_provider():
    with pytest.raises(ValueError, match="Unsupported messaging provider"):
        get_adapter("unsupported")


@pytest.mark.asyncio
async def test_adapter_preserves_send_wire_contract():
    credentials = ProviderCredentials(
        telegram_token=f"123456:{secrets.token_urlsafe(24)}",
        telegram_webhook_secret=secrets.token_urlsafe(24),
    )

    def respond(request):
        assert request.url.host == "api.telegram.org"
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 123}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await get_adapter("telegram").send(client, "123456", "hello", credentials)
    assert result.provider_message_id == "123"


def test_credentials_round_trip_through_one_serializer_without_secret_repr():
    credentials = ProviderCredentials(
        telegram_token=secrets.token_urlsafe(24), whatsapp_verify_token=secrets.token_urlsafe(24)
    )
    assert _credentials_from_payload(_credentials_payload(credentials)) == credentials
    assert credentials.telegram_token not in repr(credentials)
    assert credentials.whatsapp_verify_token not in repr(credentials)


@pytest.mark.asyncio
async def test_setup_rejects_path_injection_without_network(monkeypatch):
    monkeypatch.setattr(settings, "MESSAGING_PUBLIC_BASE_URL", "https://api.example.test")
    setup = get_adapter("telegram").setup
    assert setup is not None
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("Unexpected network"))
    ) as client:
        ok, code = await setup.configure(client, ProviderCredentials(), "../../other")
    assert not ok
    assert code == "invalid_installation_id"


@pytest.mark.asyncio
@pytest.mark.parametrize("status,generation", [("revoked", 2), ("active", 1)])
async def test_shared_credential_resolver_rejects_stale_binding(status, generation):
    db = AsyncMock(spec=AsyncSession)
    db.get.return_value = MessagingInstallation(
        id="installation", status=status, generation=generation
    )
    link = MessagingLink(installation_id="installation", generation=2, provider="telegram")
    assert await installation_credentials_by_link(db, link) is None


def test_explicit_installation_never_falls_back_to_environment_credentials():
    row = MessagingInstallation(provider="telegram", encrypted_credentials=None)
    with pytest.raises(HTTPException) as exc:
        installation_credentials(row)
    assert exc.value.status_code == 503
    assert exc.value.detail == "Provider credentials are unavailable"
