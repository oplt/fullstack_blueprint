import hashlib
import hmac
from datetime import UTC, datetime

import httpx
import pytest
from backend.modules.messaging.installations import verify_identity
from backend.modules.messaging.providers import (
    ProviderCredentials,
    normalize_telegram,
    normalize_whatsapp,
    probe,
    verify_whatsapp,
)
from backend.modules.messaging.service import digest
from fastapi import HTTPException


@pytest.mark.asyncio
async def test_whatsapp_identity_requires_requested_graph_version_and_valid_number():
    credentials = ProviderCredentials(whatsapp_phone_id="12345", whatsapp_graph_version="v25.0")

    async def verify(headers, display):
        response = httpx.Response(
            200,
            headers=headers,
            json={"id": "12345", "display_phone_number": display},
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as client:
            return await verify_identity("whatsapp", credentials, client)

    assert await verify({"facebook-api-version": "v25.0"}, "+32 470 000 001") == (
        "12345",
        "+32470000001",
    )
    for headers, display, status in [
        ({"facebook-api-version": "v26.0"}, "+32 470 000 001", 422),
        ({}, "+32 470 000 001", 422),
        ({"facebook-api-version": "v25.0"}, "+32 1", 502),
    ]:
        with pytest.raises(HTTPException) as error:
            await verify(headers, display)
        assert error.value.status_code == status


@pytest.mark.asyncio
async def test_whatsapp_probe_rejects_graph_version_fallback():
    credentials = ProviderCredentials(
        whatsapp_token="token",  # noqa: S106
        whatsapp_phone_id="12345",
        whatsapp_app_secret="secret",  # noqa: S106
        whatsapp_verify_token="long-secret",  # noqa: S106
        whatsapp_graph_version="v21.0",
    )
    response = httpx.Response(200, headers={"facebook-api-version": "v25.0"}, json={"id": "12345"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as client:
        assert await probe(client, "whatsapp", credentials) is False


def test_telegram_accepts_private_text_only():
    event = {
        "update_id": 123,
        "message": {
            "chat": {"type": "private", "id": 42},
            "from": {"id": 42, "is_bot": False},
            "date": 1700000000,
            "text": "hello",
        },
    }
    result = normalize_telegram(event)
    assert len(result) == 1
    assert result[0].address == "42"
    assert result[0].timestamp == datetime.fromtimestamp(1700000000, UTC)
    event["message"]["chat"]["type"] = "group"
    assert normalize_telegram(event) == []
    event["message"]["chat"]["type"] = "private"
    event["message"]["from"]["id"] = 43
    assert normalize_telegram(event) == []


def test_meta_signature_is_bound_to_raw_bytes():
    raw, secret = b'{"hello":1}', "test-secret"
    signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    assert verify_whatsapp(raw, signature, secret)
    assert not verify_whatsapp(raw + b" ", signature, secret)
    assert not verify_whatsapp(raw, signature, "other")
    assert not verify_whatsapp(raw, "", secret)


def test_whatsapp_filters_business_number_and_status_events():
    value = {
        "metadata": {"phone_number_id": "111"},
        "messages": [
            {
                "from": "32470000000",
                "id": "wamid.test",
                "timestamp": "1700000000",
                "type": "text",
                "text": {"body": "hello"},
            }
        ],
    }
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"field": "messages", "value": value}]}],
    }
    assert len(normalize_whatsapp(payload, "111")) == 1
    assert normalize_whatsapp(payload, "222") == []
    value["messages"][0]["type"] = "image"
    assert normalize_whatsapp(payload, "111") == []
    value.pop("messages")
    assert normalize_whatsapp(payload, "111") == []


def test_pair_digest_is_deterministic_and_not_plaintext():
    assert len(digest("a")) == 64
    assert digest("a") != digest("b")
    assert digest("a") == digest("a")
