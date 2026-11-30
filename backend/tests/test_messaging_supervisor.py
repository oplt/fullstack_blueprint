import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import DBAPIError

from backend.core.config import settings
from backend.modules.messaging.supervisor import supervise


@pytest.mark.asyncio
async def test_database_outage_recovers_without_stopping_heartbeat(monkeypatch, caplog):
    loop = asyncio.get_running_loop()
    handlers = {}
    monkeypatch.setattr(loop, "add_signal_handler", handlers.setdefault)
    monkeypatch.setattr(loop, "remove_signal_handler", lambda key: handlers.pop(key, None))
    monkeypatch.setattr(settings, "MESSAGING_WORKER_POLL_SECONDS", 0.001)
    attempts = 0

    async def claim():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise DBAPIError("select", {}, RuntimeError("offline"))
        next(iter(handlers.values()))()

    heartbeat = AsyncMock()
    await supervise(
        claim=claim,
        process=AsyncMock(),
        recover=AsyncMock(),
        cleanup=AsyncMock(),
        heartbeat=heartbeat,
    )
    assert attempts == 2
    heartbeat.assert_awaited()
    assert "database unavailable" in caplog.text
