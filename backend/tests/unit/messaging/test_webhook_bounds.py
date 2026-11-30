import pytest
from backend.modules.messaging.providers import normalize_whatsapp_batch
from backend.modules.messaging.router import _whatsapp_phone_ids


@pytest.mark.parametrize(
    "entry", [None, 1, "bad", {}, [None], [{"changes": 1}], [{"changes": [{"value": 1}]}]]
)
def test_malformed_envelope_is_rejected(entry):
    with pytest.raises(ValueError):
        _whatsapp_phone_ids({"object": "whatsapp_business_account", "entry": entry})


def test_receipt_flood_is_rejected_instead_of_acknowledged():
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "12345"},
                            "statuses": [{"id": "message", "status": "read", "timestamp": "1"}] * 3,
                        },
                    }
                ]
            }
        ],
    }
    with pytest.raises(ValueError):
        normalize_whatsapp_batch(payload, "12345", max_events=2)
