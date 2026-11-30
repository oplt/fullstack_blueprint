"""Typed provider boundary. No database, tenant policy or inference logic lives here."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import cast
from uuid import UUID

import httpx

from backend.core.config import settings

from . import providers as wire

Normalize = Callable[[dict, wire.ProviderCredentials, int], wire.NormalizedBatch]
Authenticate = Callable[[bytes, str, wire.ProviderCredentials], bool]
Probe = Callable[[httpx.AsyncClient, wire.ProviderCredentials], Awaitable[bool]]
Send = Callable[
    [httpx.AsyncClient, str, str, wire.ProviderCredentials], Awaitable[wire.DeliveryResult]
]


@dataclass(frozen=True, slots=True)
class WebhookSetup:
    configure: Callable[
        [httpx.AsyncClient, wire.ProviderCredentials, str], Awaitable[tuple[bool, str | None]]
    ]
    inspect: Callable[[httpx.AsyncClient, wire.ProviderCredentials], Awaitable[dict | None]]


@dataclass(frozen=True, slots=True)
class ProviderAdapter:
    normalize: Normalize
    authenticate: Authenticate
    probe: Probe
    send: Send
    supports_receipts: bool
    setup: WebhookSetup | None = None


def _telegram_normalize(payload: dict, _credentials: wire.ProviderCredentials, limit: int):
    return wire.normalize_telegram_batch(payload, max_events=limit)


def _whatsapp_normalize(payload: dict, credentials: wire.ProviderCredentials, limit: int):
    return wire.normalize_whatsapp_batch(payload, credentials.whatsapp_phone_id, max_events=limit)


def _telegram_auth(_raw: bytes, supplied: str, credentials: wire.ProviderCredentials) -> bool:
    return wire.equals(supplied, credentials.telegram_webhook_secret)


def _whatsapp_auth(raw: bytes, supplied: str, credentials: wire.ProviderCredentials) -> bool:
    return wire.verify_whatsapp(raw, supplied, credentials.whatsapp_app_secret)


async def _configure_telegram(
    client: httpx.AsyncClient, credentials: wire.ProviderCredentials, installation_id: str
):
    if not settings.MESSAGING_PUBLIC_BASE_URL:
        return False, "public_callback_unconfigured"
    try:
        account = str(UUID(installation_id))
    except ValueError:
        return False, "invalid_installation_id"
    url = f"{settings.MESSAGING_PUBLIC_BASE_URL}/api/v1/messaging/webhooks/telegram/{account}"
    return await wire.register_telegram_webhook(
        client, credentials, url, credentials.telegram_webhook_secret
    )


def _adapter(
    provider: wire.Provider,
    normalize: Normalize,
    authenticate: Authenticate,
    *,
    receipts: bool,
    setup: WebhookSetup | None = None,
) -> ProviderAdapter:
    async def probe(client: httpx.AsyncClient, credentials: wire.ProviderCredentials) -> bool:
        return await wire.probe(client, provider, credentials)

    async def send(
        client: httpx.AsyncClient, address: str, text: str, credentials: wire.ProviderCredentials
    ):
        return await wire.deliver(client, provider, address, text, credentials)

    return ProviderAdapter(normalize, authenticate, probe, send, receipts, setup)


_ADAPTERS: dict[wire.Provider, ProviderAdapter] = {
    "telegram": _adapter(
        "telegram",
        _telegram_normalize,
        _telegram_auth,
        receipts=False,
        setup=WebhookSetup(_configure_telegram, wire.read_telegram_webhook),
    ),
    "whatsapp": _adapter("whatsapp", _whatsapp_normalize, _whatsapp_auth, receipts=True),
}


def get_adapter(provider: str) -> ProviderAdapter:
    try:
        return _ADAPTERS[cast(wire.Provider, provider)]
    except KeyError:
        raise ValueError("Unsupported messaging provider") from None


def registered_providers() -> tuple[wire.Provider, ...]:
    return tuple(_ADAPTERS)
