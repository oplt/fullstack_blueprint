"""Mail delivery diagnostics contain outcome metadata, never message content."""

import logging
from unittest.mock import AsyncMock

import pytest
from backend.modules.notifications import jobs


@pytest.mark.asyncio
async def test_email_delivery_outcomes_are_sanitized(caplog, monkeypatch):
    monkeypatch.setattr(jobs.settings, "SMTP_HOST", "smtp.example")
    send = AsyncMock()
    monkeypatch.setattr(jobs.aiosmtplib, "send", send)
    kwargs = {
        "to": "private@example.com",
        "subject": "private subject",
        "html_body": "private body",
    }
    with caplog.at_level(logging.INFO, logger=jobs.__name__):
        await jobs.send_email(**kwargs)
        send.side_effect = OSError("private provider detail")
        with pytest.raises(OSError):
            await jobs.send_email(**kwargs)

    events = [record for record in caplog.records if getattr(record, "event", None)]
    assert [record.event for record in events] == ["email_delivered", "email_delivery_failed"]
    assert all(record.provider == "smtp" and record.duration_ms >= 0 for record in events)
    assert events[1].error_type == "OSError"
    assert all("private" not in record.getMessage() for record in events)
