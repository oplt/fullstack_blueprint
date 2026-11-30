import hashlib
import hmac
from datetime import UTC, datetime

from backend.modules.messaging.providers import (
    normalize_telegram,
    normalize_whatsapp,
    verify_whatsapp,
)
from backend.modules.messaging.service import digest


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
