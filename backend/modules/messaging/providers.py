"""Provider wire protocol, authenticity and delivery semantics.

This module intentionally contains no persistence, authorization or AI logic.
Installations pass explicit credentials in; environment-managed singletons are
only a compatibility adapter for existing deployments.
"""

import hashlib
import hmac
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Literal

import httpx

from backend.core.config import settings

from .errors import TransportErrorCode

Provider = Literal["telegram", "whatsapp"]
ReceiptStatus = Literal["accepted", "delivered", "read", "failed"]

TELEGRAM_UPDATE_ID_MAX_LENGTH = 32
WHATSAPP_MESSAGE_KEY_MAX_LENGTH = 200
WHATSAPP_NAME_MAX_LENGTH = 120
MAX_PROVIDER_ID_LENGTH = 255
HTTP_SERVER_ERROR = 500
HTTP_REQUEST_TIMEOUT = 408
HTTP_TOO_MANY_REQUESTS = 429
HTTP_UNAUTHORIZED = 401
HTTP_FORBIDDEN = 403
HTTP_BAD_REQUEST = 400
HTTP_CONFLICT = 409
TELEGRAM_OK = 200

# WhatsApp Cloud API Graph versions are operator-controlled and validated by
# settings; this module only consumes the configured value.
_GRAPH_VERSION_PATTERN = re.compile(r"v\d{1,3}\.\d{1,3}")
_TELEGRAM_TOKEN_PATTERN = re.compile(r"\d{5,20}:[A-Za-z0-9_-]{20,}")
_WHATSAPP_PHONE_ID_PATTERN = re.compile(r"\d{5,20}")
_TELEGRAM_ADDRESS_PATTERN = re.compile(r"[1-9]\d{0,19}")
_WHATSAPP_ADDRESS_PATTERN = re.compile(r"[1-9]\d{6,14}")
_WEBHOOK_SECRET_PATTERN = re.compile(r"[A-Za-z0-9_-]{8,128}")


def valid_provider_message_id(value) -> bool:
    """Accept only a real non-empty provider ID within the stored bound."""
    return isinstance(value, str) and 1 <= len(value) <= MAX_PROVIDER_ID_LENGTH


def valid_whatsapp_address(value) -> bool:
    return isinstance(value, str) and bool(_WHATSAPP_ADDRESS_PATTERN.fullmatch(value))


@dataclass(frozen=True, slots=True)
class Incoming:
    provider: Provider
    address: str
    event_key: str
    text: str
    timestamp: datetime
    remote_name: str | None = None


@dataclass(frozen=True, slots=True)
class Receipt:
    provider: Provider
    provider_message_id: str
    status: ReceiptStatus
    timestamp: datetime
    recipient: str | None = None


@dataclass(slots=True)
class NormalizedBatch:
    events: list[Incoming] = field(default_factory=list)
    receipts: list[Receipt] = field(default_factory=list)
    ignored: int = 0
    invalid: int = 0


@dataclass(frozen=True, slots=True, repr=False)
class ProviderCredentials:
    telegram_token: str = ""
    telegram_webhook_secret: str = ""
    telegram_bot_username: str = ""
    whatsapp_token: str = ""
    whatsapp_phone_id: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_graph_version: str = ""
    whatsapp_display_number: str = ""


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    provider_message_id: str
    accepted_at: datetime


class DeliveryError(Exception):
    """Safe provider failure.

    ``retryable`` means the provider demonstrably did not accept the message.
    ``uncertain`` means a crash/timeout/5xx makes a resend unsafe.
    """

    def __init__(
        self,
        code: TransportErrorCode,
        *,
        retryable: bool = False,
        uncertain: bool = False,
        retry_after_seconds: int | None = None,
    ):
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.uncertain = uncertain
        self.retry_after_seconds = retry_after_seconds


def telegram_credentials() -> ProviderCredentials:
    return ProviderCredentials(
        telegram_token=settings.MESSAGING_TELEGRAM_TOKEN,
        telegram_webhook_secret=settings.MESSAGING_TELEGRAM_WEBHOOK_SECRET,
        telegram_bot_username=settings.MESSAGING_TELEGRAM_BOT_USERNAME,
    )


def whatsapp_credentials() -> ProviderCredentials:
    return ProviderCredentials(
        whatsapp_token=settings.MESSAGING_WHATSAPP_TOKEN,
        whatsapp_phone_id=settings.MESSAGING_WHATSAPP_PHONE_ID,
        whatsapp_app_secret=settings.MESSAGING_WHATSAPP_APP_SECRET,
        whatsapp_verify_token=settings.MESSAGING_WHATSAPP_VERIFY_TOKEN,
        whatsapp_graph_version=settings.MESSAGING_WHATSAPP_GRAPH_VERSION,
        whatsapp_display_number=settings.MESSAGING_WHATSAPP_DISPLAY_NUMBER,
    )


def env_credentials(provider: Provider) -> ProviderCredentials:
    return telegram_credentials() if provider == "telegram" else whatsapp_credentials()


def configured(provider: Provider) -> bool:
    if not settings.MESSAGING_ENABLED:
        return False
    if provider == "telegram":
        credentials = telegram_credentials()
        return bool(credentials.telegram_token and credentials.telegram_webhook_secret)
    credentials = whatsapp_credentials()
    return bool(
        settings.MESSAGING_WHATSAPP_ENABLED
        and credentials.whatsapp_token
        and credentials.whatsapp_phone_id
        and credentials.whatsapp_app_secret
        and credentials.whatsapp_verify_token
        and _GRAPH_VERSION_PATTERN.fullmatch(credentials.whatsapp_graph_version)
    )


def credentials_configured(provider: Provider, credentials: ProviderCredentials) -> bool:
    if provider == "telegram":
        return bool(
            _TELEGRAM_TOKEN_PATTERN.fullmatch(credentials.telegram_token or "")
            and _WEBHOOK_SECRET_PATTERN.fullmatch(credentials.telegram_webhook_secret or "")
        )
    return bool(
        credentials.whatsapp_token
        and _WHATSAPP_PHONE_ID_PATTERN.fullmatch(credentials.whatsapp_phone_id or "")
        and credentials.whatsapp_app_secret
        and _WEBHOOK_SECRET_PATTERN.fullmatch(credentials.whatsapp_verify_token or "")
        and _GRAPH_VERSION_PATTERN.fullmatch(credentials.whatsapp_graph_version or "")
    )


def equals(actual: str, expected: str) -> bool:
    return bool(expected) and hmac.compare_digest(actual.encode(), expected.encode())


def digest_secret(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def verify_whatsapp(raw: bytes, signature: str, secret: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return bool(secret) and equals(signature, expected)


def graph_version_matches(response: httpx.Response, credentials: ProviderCredentials) -> bool:
    """Detect Graph's silent upgrade of an expired requested API version."""
    return response.headers.get("facebook-api-version") == credentials.whatsapp_graph_version


def graph_url(credentials: ProviderCredentials) -> str:
    version = credentials.whatsapp_graph_version
    if not _GRAPH_VERSION_PATTERN.fullmatch(version):
        raise DeliveryError("invalid_provider_config")
    phone = credentials.whatsapp_phone_id
    if not _WHATSAPP_PHONE_ID_PATTERN.fullmatch(phone or ""):
        raise DeliveryError("invalid_provider_config")
    return f"https://graph.facebook.com/{version}/{phone}/messages"


def _timestamp(value) -> datetime:
    if isinstance(value, bool):
        raise ValueError("boolean timestamp")
    seconds = int(value)
    return datetime.fromtimestamp(seconds, UTC)


def normalize_telegram(payload: dict, *, max_events: int | None = None) -> list[Incoming]:
    return normalize_telegram_batch(payload, max_events=max_events).events


def normalize_telegram_batch(payload: dict, *, max_events: int | None = None) -> NormalizedBatch:
    batch = NormalizedBatch()
    try:
        message = payload["message"]
        chat, sender = message["chat"], message["from"]
        if chat["type"] != "private" or sender.get("is_bot") or sender["id"] != chat["id"]:
            batch.ignored += 1
            return batch
        address = str(sender["id"])
        text = message["text"]
        key = str(payload["update_id"])
        if not _TELEGRAM_ADDRESS_PATTERN.fullmatch(address) or not isinstance(text, str):
            batch.invalid += 1
            return batch
        if not key.isdigit() or len(key) > TELEGRAM_UPDATE_ID_MAX_LENGTH:
            batch.invalid += 1
            return batch
        name = sender.get("first_name") or sender.get("username")
        batch.events.append(
            Incoming(
                "telegram",
                address,
                key,
                text,
                _timestamp(message["date"]),
                str(name)[:WHATSAPP_NAME_MAX_LENGTH] if name else None,
            )
        )
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError, OSError):
        batch.invalid += 1
    if max_events is not None and len(batch.events) > max_events:
        from .envelopes import BatchTooLarge  # noqa: PLC0415

        raise BatchTooLarge("Webhook event limit exceeded")
    return batch


def normalize_whatsapp(
    payload: dict, phone_id: str, *, max_events: int | None = None
) -> list[Incoming]:
    return normalize_whatsapp_batch(payload, phone_id, max_events=max_events).events


def _normalize_whatsapp_statuses(batch: NormalizedBatch, statuses: list) -> None:
    for item in statuses:
        try:
            key = item["id"]
            raw_status = item["status"]
            status = str(raw_status).lower()
            recipient = item.get("recipient_id")
            if (
                not valid_provider_message_id(key)
                or not isinstance(raw_status, str)
                or status not in {"sent", "delivered", "read", "failed"}
                # Meta supplies recipient_id on message status webhooks. Requiring
                # it prevents unverifiable evidence from occupying a dedupe slot.
                or not valid_whatsapp_address(recipient)
            ):
                batch.invalid += 1
                continue
            batch.receipts.append(
                Receipt(
                    "whatsapp",
                    key,
                    "accepted" if status == "sent" else status,  # type: ignore[arg-type]
                    _timestamp(item["timestamp"]),
                    recipient,
                )
            )
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError, OSError):
            batch.invalid += 1


def normalize_whatsapp_batch(  # noqa: C901
    payload: dict, phone_id: str, *, max_events: int | None = None
) -> NormalizedBatch:
    batch = NormalizedBatch()
    if payload.get("object") != "whatsapp_business_account":
        batch.ignored += 1
        return batch
    from .envelopes import whatsapp_values  # noqa: PLC0415

    for value in whatsapp_values(
        payload, max_events if max_events is not None else settings.MESSAGING_MAX_EVENTS
    ):
        if value["metadata"]["phone_number_id"] != phone_id:
            continue
        contact_names = _whatsapp_contact_names(value.get("contacts", []), batch)
        statuses = value.get("statuses")
        if isinstance(statuses, list):
            _normalize_whatsapp_statuses(batch, statuses)
        messages = value.get("messages", []) or []
        if not isinstance(messages, list):
            batch.invalid += 1
            continue
        for msg in messages:
            try:
                if not isinstance(msg, dict):
                    batch.invalid += 1
                    continue
                if msg.get("type") != "text":
                    batch.ignored += 1
                    continue
                address, key, text = msg["from"], msg["id"], msg["text"]["body"]
                if (
                    not isinstance(address, str)
                    or not _WHATSAPP_ADDRESS_PATTERN.fullmatch(address)
                    or not isinstance(key, str)
                    or not 1 <= len(key) <= WHATSAPP_MESSAGE_KEY_MAX_LENGTH
                    or not isinstance(text, str)
                ):
                    batch.invalid += 1
                    continue
                batch.events.append(
                    Incoming(
                        "whatsapp",
                        address,
                        key,
                        text,
                        _timestamp(msg["timestamp"]),
                        contact_names.get(address),
                    )
                )
            except (KeyError, TypeError, ValueError, OverflowError, AttributeError, OSError):
                batch.invalid += 1
    return batch


def _whatsapp_contact_names(contacts: list, batch: NormalizedBatch) -> dict[str, str]:
    names = {}
    for contact in contacts:
        if not isinstance(contact, dict):
            batch.invalid += 1
            continue
        address = contact.get("wa_id")
        profile = contact.get("profile")
        name = profile.get("name") if isinstance(profile, dict) else None
        if (
            isinstance(address, str)
            and _WHATSAPP_ADDRESS_PATTERN.fullmatch(address)
            and isinstance(name, str)
        ):
            names[address] = name[:WHATSAPP_NAME_MAX_LENGTH]
        elif address is not None or profile is not None:
            batch.invalid += 1
    return names


def _retry_after(response: httpx.Response) -> int | None:
    raw = response.headers.get("Retry-After")
    if not raw:
        return None
    try:
        seconds = int(raw)
    except ValueError:
        try:
            deadline = parsedate_to_datetime(raw)
            if deadline.tzinfo is None:
                return None
            seconds = math.ceil((deadline - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None
    return max(1, seconds)


def _telegram_error(response: httpx.Response) -> DeliveryError:
    retry_after = _retry_after(response)
    try:
        body = response.json()
    except ValueError:
        body = {}
    parameters = body.get("parameters") if isinstance(body, dict) else None
    if retry_after is None and isinstance(parameters, dict):
        retry_value = parameters.get("retry_after")
        if isinstance(retry_value, int) and retry_value > 0:
            retry_after = retry_value
    status = response.status_code
    if status == HTTP_TOO_MANY_REQUESTS:
        return DeliveryError(
            "provider_rate_limited", retryable=True, retry_after_seconds=retry_after
        )
    if status in {HTTP_UNAUTHORIZED, HTTP_FORBIDDEN}:
        return DeliveryError("provider_auth_failed")
    if status >= HTTP_SERVER_ERROR:
        return DeliveryError("provider_unavailable", uncertain=True)
    if status == HTTP_REQUEST_TIMEOUT:
        return DeliveryError("provider_timeout", uncertain=True)
    return DeliveryError("provider_rejected")


def _whatsapp_error(response: httpx.Response) -> DeliveryError:
    retry_after = _retry_after(response)
    status = response.status_code
    if status == HTTP_TOO_MANY_REQUESTS:
        return DeliveryError(
            "provider_rate_limited", retryable=True, retry_after_seconds=retry_after
        )
    if status in {HTTP_UNAUTHORIZED, HTTP_FORBIDDEN}:
        return DeliveryError("provider_auth_failed")
    if status >= HTTP_SERVER_ERROR:
        return DeliveryError("provider_unavailable", uncertain=True)
    if status == HTTP_REQUEST_TIMEOUT:
        return DeliveryError("provider_timeout", uncertain=True)
    if status in {HTTP_BAD_REQUEST, HTTP_CONFLICT}:
        return DeliveryError("provider_rejected")
    return DeliveryError("provider_rejected")


def _telegram_message_id(body: dict) -> str:
    try:
        if not body.get("ok"):
            raise DeliveryError("provider_rejected")
        message_id = body["result"]["message_id"]
        if type(message_id) is not int or message_id <= 0:
            raise DeliveryError("invalid_provider_response", uncertain=True)
        value = str(message_id)
        if not value or len(value) > MAX_PROVIDER_ID_LENGTH:
            raise DeliveryError("invalid_provider_response", uncertain=True)
        return value
    except (KeyError, TypeError, AttributeError):
        raise DeliveryError("invalid_provider_response", uncertain=True) from None


def _whatsapp_message_id(body: dict) -> str:
    try:
        value = body["messages"][0]["id"]
        if not isinstance(value, str):
            raise DeliveryError("invalid_provider_response", uncertain=True)
        if not value or len(value) > MAX_PROVIDER_ID_LENGTH:
            raise DeliveryError("invalid_provider_response", uncertain=True)
        return value
    except (KeyError, IndexError, TypeError, AttributeError):
        raise DeliveryError("invalid_provider_response", uncertain=True) from None


async def deliver(
    client: httpx.AsyncClient,
    provider: Provider,
    address: str,
    text: str,
    credentials: ProviderCredentials | None = None,
) -> DeliveryResult:
    credentials = credentials or env_credentials(provider)
    if not credentials_configured(provider, credentials):
        raise DeliveryError("provider_disabled")
    if provider == "telegram":
        if not _TELEGRAM_ADDRESS_PATTERN.fullmatch(address):
            raise DeliveryError("invalid_recipient")
        url = f"https://api.telegram.org/bot{credentials.telegram_token}/sendMessage"
        payload = {"chat_id": address, "text": text, "link_preview_options": {"is_disabled": True}}
        headers = {}
    else:
        if not _WHATSAPP_ADDRESS_PATTERN.fullmatch(address):
            raise DeliveryError("invalid_recipient")
        url = graph_url(credentials)
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": address,
            "type": "text",
            "text": {"body": text, "preview_url": False},
        }
        headers = {"Authorization": f"Bearer {credentials.whatsapp_token}"}
    try:
        response = await client.post(url, json=payload, headers=headers)
    except httpx.HTTPError:
        # Never log raw HTTP exceptions: Telegram URLs contain bot tokens.
        raise DeliveryError("delivery_unconfirmed", uncertain=True) from None
    if not response.is_success:
        raise _telegram_error(response) if provider == "telegram" else _whatsapp_error(response)
    try:
        body = response.json()
    except ValueError:
        raise DeliveryError("invalid_provider_response", uncertain=True) from None
    value = _telegram_message_id(body) if provider == "telegram" else _whatsapp_message_id(body)
    return DeliveryResult(provider_message_id=value, accepted_at=datetime.now(UTC))


async def probe(
    client: httpx.AsyncClient, provider: Provider, credentials: ProviderCredentials
) -> bool:
    """Read-only provider identity probe used by credential tests."""
    if not credentials_configured(provider, credentials):
        return False
    try:
        if provider == "telegram":
            response = await client.get(
                f"https://api.telegram.org/bot{credentials.telegram_token}/getMe"
            )
        else:
            response = await client.get(
                graph_url(credentials).removesuffix("/messages"),
                headers={"Authorization": f"Bearer {credentials.whatsapp_token}"},
            )
        return (
            response.status_code == TELEGRAM_OK
            and (provider != "whatsapp" or graph_version_matches(response, credentials))
            and bool(response.json().get("ok", True))
        )
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        return False


async def discover_telegram_identity(
    client: httpx.AsyncClient, credentials: ProviderCredentials
) -> tuple[str | None, str | None, str | None]:
    """Return (remote_account_id, username, error_code) without exposing the token."""
    if not credentials.telegram_token:
        return None, None, "provider_disabled"
    try:
        response = await client.get(
            f"https://api.telegram.org/bot{credentials.telegram_token}/getMe"
        )
        body = response.json()
    except (httpx.HTTPError, ValueError):
        return None, None, "provider_unreachable"
    if response.status_code != TELEGRAM_OK or not isinstance(body, dict) or not body.get("ok"):
        return None, None, "provider_rejected"
    result = body.get("result") or {}
    if not isinstance(result, dict) or result.get("is_bot") is not True:
        return None, None, "provider_rejected"
    account_id = result.get("id")
    username = result.get("username")
    if (
        type(account_id) is not int
        or account_id <= 0
        or not isinstance(username, str)
        or not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username)
    ):
        return None, None, "provider_rejected"
    return (
        str(account_id) if account_id is not None else None,
        str(username) if username else None,
        None,
    )


async def register_telegram_webhook(
    client: httpx.AsyncClient, credentials: ProviderCredentials, url: str, secret: str
) -> tuple[bool, str | None]:
    try:
        response = await client.post(
            f"https://api.telegram.org/bot{credentials.telegram_token}/setWebhook",
            json={"url": url, "secret_token": secret, "allowed_updates": ["message"]},
        )
        body = response.json()
    except (httpx.HTTPError, ValueError):
        return False, "provider_unreachable"
    if response.status_code == TELEGRAM_OK and isinstance(body, dict) and body.get("ok"):
        return True, None
    return False, "provider_rejected"


async def read_telegram_webhook(
    client: httpx.AsyncClient, credentials: ProviderCredentials
) -> dict | None:
    try:
        response = await client.get(
            f"https://api.telegram.org/bot{credentials.telegram_token}/getWebhookInfo"
        )
        if response.status_code != TELEGRAM_OK:
            return None
        body = response.json()
        return body if body.get("ok") else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
