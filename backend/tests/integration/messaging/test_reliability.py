from datetime import UTC, datetime

import httpx
import pytest
from backend.modules.messaging.envelopes import BatchTooLarge
from backend.modules.messaging.providers import (
    DeliveryError,
    _telegram_error,
    _whatsapp_error,
    normalize_telegram_batch,
    normalize_whatsapp_batch,
)
from backend.modules.messaging.service import IngestSummary, decode_cursor, encode_cursor, now


def _response(status: int, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        status, headers=headers or {}, request=httpx.Request("POST", "https://example.test")
    )


def test_normalization_bounds_event_count_and_reports_ignored_types():
    telegram = {
        "update_id": 123,
        "message": {
            "chat": {"type": "private", "id": 42},
            "from": {"id": 42, "is_bot": False},
            "date": 1700000000,
            "text": "hello",
        },
    }
    with pytest.raises(BatchTooLarge):
        normalize_telegram_batch(telegram, max_events=0)

    whatsapp = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "111"},
                            "statuses": [
                                {
                                    "id": "wamid.1",
                                    "status": "delivered",
                                    "timestamp": "1700000000",
                                    "recipient_id": "32470000001",
                                }
                            ],
                            "messages": [
                                {
                                    "from": "32470000000",
                                    "id": "wamid.2",
                                    "timestamp": "1700000000",
                                    "type": "image",
                                }
                            ],
                        },
                    }
                ]
            }
        ],
    }
    batch = normalize_whatsapp_batch(whatsapp, "111")
    assert batch.events == []
    assert batch.ignored == 1
    assert len(batch.receipts) == 1
    assert batch.receipts[0].status == "delivered"


def test_whatsapp_contact_name_maps_by_authenticated_wa_id():
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "111"},
                            "contacts": [
                                {"wa_id": "32470000000", "profile": {"name": "Ari"}},
                                {"wa_id": "32479999999", "profile": {"name": "Other"}},
                            ],
                            "messages": [
                                {
                                    "from": "32470000000",
                                    "id": "wamid.1",
                                    "timestamp": "1700000000",
                                    "type": "text",
                                    "text": {"body": "hello"},
                                    "profile": {"name": "Untrusted"},
                                }
                            ],
                        },
                    }
                ]
            }
        ],
    }

    batch = normalize_whatsapp_batch(payload, "111")

    assert batch.events[0].remote_name == "Ari"


def test_provider_error_classification_is_conservative():
    rate_limited = _telegram_error(_response(429, {"Retry-After": "12"}))
    assert rate_limited.retryable is True
    assert rate_limited.uncertain is False
    assert rate_limited.retry_after_seconds == 12

    server_error = _whatsapp_error(_response(500))
    assert server_error.uncertain is True
    assert server_error.retryable is False

    auth = _whatsapp_error(_response(401))
    assert auth.code == "provider_auth_failed"
    assert auth.retryable is False

    timeout = _whatsapp_error(_response(408))
    assert timeout.uncertain is True


def test_delivery_error_defaults_are_not_retryable():
    error = DeliveryError("example")
    assert error.retryable is False
    assert error.uncertain is False


def test_ingest_summary_merge_is_additive():
    left = IngestSummary(accepted=1, ignored=2, invalid=3, duplicates=4, throttled=5, receipts=6)
    right = IngestSummary(accepted=1, ignored=1, invalid=1, duplicates=1, throttled=1, receipts=1)
    merged = left.merge(right)
    assert merged.as_dict() == {
        "accepted": 2,
        "ignored": 3,
        "invalid": 4,
        "duplicates": 5,
        "throttled": 6,
        "receipts": 7,
    }


def test_cursor_round_trip_and_invalid_values():
    class Row:
        created_at = now()
        id = "00000000-0000-0000-0000-000000000001"

    cursor = encode_cursor(Row())  # type: ignore[arg-type]
    assert decode_cursor(cursor) == (Row.created_at, "00000000-0000-0000-0000-000000000001")
    try:
        decode_cursor("%%%")
    except Exception as exc:
        assert "cursor" in str(exc).lower()
    else:
        raise AssertionError("invalid cursor must fail")


def test_timestamp_utc_conversion_is_deterministic():
    assert datetime.fromtimestamp(1700000000, UTC).year == 2023
