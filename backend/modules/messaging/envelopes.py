"""Bound authenticated webhook envelopes before normalizing or partitioning them."""

MAX_ENVELOPE_NODES = 4096


class InvalidEnvelope(ValueError):
    pass


class BatchTooLarge(ValueError):
    pass


def _bounded(payload: dict) -> None:
    # Count all nested data, including ignored envelope fields and contacts.
    pending = [payload]
    nodes = 0
    while pending:
        value = pending.pop()
        nodes += 1
        if nodes > MAX_ENVELOPE_NODES:
            raise BatchTooLarge("Webhook envelope is too complex")
        if isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)


def _collection(value: dict, key: str, default=None) -> list:
    items = value.get(key, default)
    if not isinstance(items, list):
        raise InvalidEnvelope("Invalid event collection")
    return items


def _message_value(change) -> dict | None:
    if not isinstance(change, dict) or not isinstance(change.get("value"), dict):
        raise InvalidEnvelope("Invalid change value")
    if change.get("field") != "messages":
        return None
    value = change["value"]
    metadata = value.get("metadata")
    if not isinstance(metadata, dict) or not isinstance(metadata.get("phone_number_id"), str):
        raise InvalidEnvelope("Invalid phone metadata")
    _collection(value, "contacts", [])
    return value


def whatsapp_values(payload: dict, max_events: int) -> list[dict]:
    if payload.get("object") != "whatsapp_business_account":
        raise InvalidEnvelope("Unsupported WhatsApp envelope")
    _bounded(payload)
    entries = _collection(payload, "entry")
    values = []
    events = 0
    for entry in entries:
        if not isinstance(entry, dict):
            raise InvalidEnvelope("Invalid changes")
        for change in _collection(entry, "changes"):
            value = _message_value(change)
            if value is None:
                continue
            events += len(_collection(value, "messages", [])) + len(
                _collection(value, "statuses", [])
            )
            if events > max_events:
                raise BatchTooLarge("Webhook event limit exceeded")
            values.append(value)
    return values
