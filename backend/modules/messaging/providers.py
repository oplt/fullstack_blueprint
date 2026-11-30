"""Provider-specific wire protocol. No AI, persistence or authorization here."""

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

import httpx

from backend.core.config import settings

Provider = Literal["telegram", "whatsapp"]

TELEGRAM_UPDATE_ID_MAX_LENGTH = 32
WHATSAPP_MESSAGE_KEY_MAX_LENGTH = 200
HTTP_SERVER_ERROR = 500
HTTP_REQUEST_TIMEOUT = 408


@dataclass(frozen=True, slots=True)
class Incoming:
    provider: Provider
    address: str
    event_key: str
    text: str
    timestamp: datetime


class DeliveryError(Exception):
    def __init__(self, code: str, *, uncertain: bool = False):
        super().__init__(code)
        self.code = code
        self.uncertain = uncertain


def configured(provider: Provider) -> bool:
    if not settings.MESSAGING_ENABLED:
        return False
    if provider == "telegram":
        return bool(
            settings.MESSAGING_TELEGRAM_TOKEN and settings.MESSAGING_TELEGRAM_WEBHOOK_SECRET
        )
    return bool(
        settings.MESSAGING_WHATSAPP_ENABLED
        and settings.MESSAGING_WHATSAPP_TOKEN
        and settings.MESSAGING_WHATSAPP_PHONE_ID
        and settings.MESSAGING_WHATSAPP_APP_SECRET
        and settings.MESSAGING_WHATSAPP_VERIFY_TOKEN
        and re.fullmatch(r"v\d+\.\d+", settings.MESSAGING_WHATSAPP_GRAPH_VERSION)
    )


def equals(actual: str, expected: str) -> bool:
    return bool(expected) and hmac.compare_digest(actual.encode(), expected.encode())


def verify_whatsapp(raw: bytes, signature: str, secret: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return bool(secret) and equals(signature, expected)


def normalize_telegram(payload: dict) -> list[Incoming]:
    try:
        message = payload["message"]
        chat, sender = message["chat"], message["from"]
        if chat["type"] != "private" or sender.get("is_bot") or sender["id"] != chat["id"]:
            return []
        address = str(sender["id"])
        text, key = message["text"], str(payload["update_id"])
        if not re.fullmatch(r"[1-9]\d{0,19}", address) or not isinstance(text, str):
            return []
        if not key.isdigit() or len(key) > TELEGRAM_UPDATE_ID_MAX_LENGTH:
            return []
        return [
            Incoming("telegram", address, key, text, datetime.fromtimestamp(message["date"], UTC))
        ]
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError, OSError):
        return []


def normalize_whatsapp(payload: dict, phone_id: str) -> list[Incoming]:
    events = []
    if payload.get("object") != "whatsapp_business_account":
        return events
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            if (
                change.get("field") != "messages"
                or value.get("metadata", {}).get("phone_number_id") != phone_id
            ):
                continue
            for msg in value.get("messages", []):
                try:
                    if msg["type"] != "text":
                        continue
                    address, key, text = msg["from"], msg["id"], msg["text"]["body"]
                    if (
                        not re.fullmatch(r"[1-9]\d{6,14}", address)
                        or not isinstance(key, str)
                        or not 1 <= len(key) <= WHATSAPP_MESSAGE_KEY_MAX_LENGTH
                        or not isinstance(text, str)
                    ):
                        continue
                    events.append(
                        Incoming(
                            "whatsapp",
                            address,
                            key,
                            text,
                            datetime.fromtimestamp(int(msg["timestamp"]), UTC),
                        )
                    )
                except (KeyError, TypeError, ValueError, OverflowError, AttributeError, OSError):
                    continue
    return events


async def deliver(client: httpx.AsyncClient, provider: Provider, address: str, text: str) -> str:
    if not configured(provider):
        raise DeliveryError("provider_disabled")
    if provider == "telegram":
        url = f"https://api.telegram.org/bot{settings.MESSAGING_TELEGRAM_TOKEN}/sendMessage"
        payload = {"chat_id": address, "text": text, "link_preview_options": {"is_disabled": True}}
        headers = {}
    else:
        version = settings.MESSAGING_WHATSAPP_GRAPH_VERSION
        phone = settings.MESSAGING_WHATSAPP_PHONE_ID
        if not phone.isdigit():
            raise DeliveryError("invalid_provider_config")
        url = f"https://graph.facebook.com/{version}/{phone}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": address,
            "type": "text",
            "text": {"body": text, "preview_url": False},
        }
        headers = {"Authorization": f"Bearer {settings.MESSAGING_WHATSAPP_TOKEN}"}
    try:
        response = await client.post(url, json=payload, headers=headers)
        if (
            response.status_code >= HTTP_SERVER_ERROR
            or response.status_code == HTTP_REQUEST_TIMEOUT
        ):
            raise DeliveryError("provider_unavailable", uncertain=True)
        if not response.is_success:
            raise DeliveryError("provider_rejected")
        body = response.json()
        if provider == "telegram":
            if not body.get("ok"):
                raise DeliveryError("provider_rejected")
            return str(body["result"]["message_id"])
        return str(body["messages"][0]["id"])
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        # Do not log raw HTTP exceptions: Telegram URLs contain bot tokens.
        raise DeliveryError("delivery_unconfirmed", uncertain=True) from None
