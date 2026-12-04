from datetime import UTC, datetime, timedelta

import pytest
from backend.api.router import build_api_router
from backend.core.config import settings
from backend.core.processing_policy import ProcessingPolicy, use_policy
from backend.modules.messaging import service
from backend.modules.messaging.models import MessagingLink, now
from backend.modules.messaging.providers import (
    DeliveryError,
    ProviderCredentials,
    credentials_configured,
    graph_url,
)
from backend.modules.messaging.router import _whatsapp_phone_ids
from backend.modules.messaging.schemas import InstallationCreate, SendRequest
from fastapi import HTTPException
from pydantic import ValidationError


def messaging_paths() -> set[str]:
    config = settings.model_copy(update={"MESSAGING_ENABLED": True})
    return {route.path for route in build_api_router(config).routes if "/messaging" in route.path}


def test_messaging_routes_are_registered_when_enabled() -> None:
    paths = messaging_paths()
    assert "/api/v1/messaging/installations" in paths
    assert "/api/v1/messaging/pair/{pair_id}/confirm" in paths
    assert "/api/v1/messaging/webhooks/telegram/{installation_id}" in paths
    assert "/api/v1/messaging/webhooks/whatsapp/{installation_id}" in paths


def test_messaging_routes_disappear_when_disabled() -> None:
    config = settings.model_copy(update={"MESSAGING_ENABLED": False})
    paths = {route.path for route in build_api_router(config).routes}
    assert not any(path.startswith("/api/v1/messaging") for path in paths)


def test_send_schema_rejects_extra_fields_and_bad_request_ids() -> None:
    with pytest.raises(ValidationError):
        SendRequest(provider="telegram", text="hi", request_id="not-a-uuid", extra=1)


def test_send_schema_requires_reviewed_binding() -> None:
    with pytest.raises(ValidationError):
        SendRequest(
            provider="telegram", text="hi", request_id="00000000-0000-0000-0000-000000000001"
        )


def test_installation_schema_keeps_secrets_write_only() -> None:
    payload = InstallationCreate(provider="telegram", telegram_token="secret-token")  # noqa: S106
    credentials = payload.to_credentials()
    assert credentials.telegram_token == "secret-token"  # noqa: S105
    assert "secret-token" not in repr(payload)


def test_graph_url_requires_supported_shape() -> None:
    credentials = ProviderCredentials(whatsapp_phone_id="12345", whatsapp_graph_version="v21.0")
    assert graph_url(credentials).endswith("/12345/messages")
    with pytest.raises(DeliveryError):
        graph_url(ProviderCredentials(whatsapp_phone_id="12345", whatsapp_graph_version="twenty"))


def test_whatsapp_installation_requires_explicit_graph_version() -> None:
    payload = InstallationCreate(provider="whatsapp", whatsapp_phone_id="12345")
    assert payload.to_credentials().whatsapp_graph_version == ""


def test_provider_credentials_require_secret_shaped_values() -> None:
    assert not credentials_configured(
        "telegram",
        ProviderCredentials(telegram_token="x"),  # noqa: S106
    )
    assert not credentials_configured(
        "whatsapp",
        ProviderCredentials(
            whatsapp_token="token",  # noqa: S106
            whatsapp_phone_id="not-a-phone",
            whatsapp_app_secret="secret",  # noqa: S106
            whatsapp_verify_token="short",  # noqa: S106
            whatsapp_graph_version="v21.0",
        ),
    )


def test_whatsapp_phone_ids_are_extracted_from_metadata() -> None:
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {"changes": [{"field": "messages", "value": {"metadata": {"phone_number_id": "111"}}}]},
            {"changes": [{"field": "messages", "value": {"metadata": {"phone_number_id": "222"}}}]},
        ],
    }
    assert _whatsapp_phone_ids(payload) == {"111", "222"}


def test_whatsapp_window_uses_configured_grace(monkeypatch) -> None:
    link = MessagingLink(
        user_id="u",
        provider="whatsapp",
        address="32470000000",
        created_at=now(),
        last_inbound_at=now() - timedelta(hours=23, minutes=57),
    )
    assert service.window_open(link) is True
    monkeypatch.setattr(settings, "MESSAGING_WHATSAPP_SESSION_GRACE_MINUTES", 5)
    assert service.window_open(link) is False


def test_whatsapp_window_never_exceeds_provider_cap(monkeypatch) -> None:
    link = MessagingLink(
        user_id="u",
        provider="whatsapp",
        address="32470000000",
        created_at=now(),
        last_inbound_at=now() - timedelta(hours=24, seconds=1),
    )
    monkeypatch.setattr(settings, "MESSAGING_WHATSAPP_SESSION_HOURS", 48)
    monkeypatch.setattr(settings, "MESSAGING_WHATSAPP_SESSION_GRACE_MINUTES", 0)
    assert service.window_open(link) is False


def test_local_only_policy_blocks_external_delivery() -> None:
    with use_policy(ProcessingPolicy.LOCAL_ONLY):
        assert service.external_delivery_allowed() is False
        with pytest.raises(HTTPException):
            service.ensure_external_delivery_allowed()


def test_telegram_link_window_is_always_open() -> None:
    link = MessagingLink(
        user_id="u",
        provider="telegram",
        address="42",
        created_at=now(),
        last_inbound_at=datetime(2000, 1, 1, tzinfo=UTC),
    )
    assert service.window_open(link) is True
