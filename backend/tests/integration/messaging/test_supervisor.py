import asyncio
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.modules.messaging import router as messaging_router
from backend.modules.messaging import supervisor, worker
from backend.modules.messaging.models import MessagingJob, now
from backend.modules.messaging.supervisor import maintenance_loop, supervise
from backend.tests.factories.messaging import seed_account
from sqlalchemy.exc import DBAPIError


def signal_handlers(monkeypatch):
    loop = asyncio.get_running_loop()
    handlers = {}
    monkeypatch.setattr(loop, "add_signal_handler", handlers.setdefault)
    monkeypatch.setattr(loop, "remove_signal_handler", lambda key: handlers.pop(key, None))
    return handlers


@pytest.mark.asyncio
async def test_database_outage_recovers_without_stopping_heartbeat(monkeypatch, caplog):
    handlers = signal_handlers(monkeypatch)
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


@pytest.mark.asyncio
async def test_http_client_stays_open_until_drain_finishes(monkeypatch):
    handlers = signal_handlers(monkeypatch)
    monkeypatch.setattr(settings, "MESSAGING_WORKER_POLL_SECONDS", 0.001)
    client_open_during_process = False

    class FakeClient:
        open = False

        async def __aenter__(self):
            self.open = True
            return self

        async def __aexit__(self, *_args):
            self.open = False

    fake = FakeClient()
    monkeypatch.setattr(supervisor.httpx, "AsyncClient", lambda **_kwargs: fake)
    claimed = False

    async def claim():
        nonlocal claimed
        if not claimed:
            claimed = True
            return "job", "token"
        next(iter(handlers.values()))()
        return None

    async def process(client, _job_id, _token):
        nonlocal client_open_during_process
        await asyncio.sleep(0.05)
        assert client is fake
        client_open_during_process = fake.open

    await supervise(
        claim=claim,
        process=process,
        recover=AsyncMock(),
        cleanup=AsyncMock(),
        heartbeat=AsyncMock(),
    )

    assert client_open_during_process is True
    assert fake.open is False


@pytest.mark.asyncio
async def test_drain_bounds_cancellation_of_stubborn_task(monkeypatch):
    monkeypatch.setattr(supervisor, "WORKER_DRAIN_SECONDS", 0.01)
    monkeypatch.setattr(supervisor, "CANCELLATION_GRACE_SECONDS", 0.05)

    async def stubborn():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            await asyncio.sleep(0.01)
            raise

    task = asyncio.create_task(stubborn())
    await asyncio.sleep(0)
    started = asyncio.get_running_loop().time()

    await supervisor.drain({task})

    assert asyncio.get_running_loop().time() - started < 1
    assert task.done()


@pytest.mark.asyncio
async def test_failed_maintenance_is_rescheduled_without_waiting_an_hour(monkeypatch):
    monkeypatch.setattr(supervisor, "MAINTENANCE_RETRY_BASE_SECONDS", 0.01)
    monkeypatch.setattr(supervisor, "MAINTENANCE_RETRY_MAX_SECONDS", 0.02)
    stopped = asyncio.Event()
    calls = 0

    async def cleanup():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("maintenance unavailable")
        stopped.set()

    state = supervisor.MaintenanceState(interval=0.01)
    await asyncio.wait_for(
        maintenance_loop("cleanup", stopped, cleanup, state),
        timeout=1,
    )

    assert calls == 2
    assert state.failures == 0


@pytest.mark.asyncio
async def test_heartbeat_does_not_zero_terminal_queue_gauges(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    db.add(
        MessagingJob(
            id="terminal-job",
            link_id=link.id,
            installation_id=link.installation_id,
            installation_scope=link.installation_scope,
            installation_generation=link.generation,
            binding_epoch=link.binding_epoch,
            recipient_address=link.address,
            provider="telegram",
            event_key="terminal",
            direction="outbound",
            text="done",
            status="accepted",
            next_attempt_at=now(),
        )
    )
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    class Redis:
        def __init__(self):
            self.value = None

        async def set(self, _key, value, **_kwargs):
            self.value = value

    redis = Redis()

    def fake_redis():
        return redis

    monkeypatch.setattr("backend.core.cache.get_redis_client", fake_redis)
    worker.messaging_queue_depth.labels(status="accepted").set(7)

    await worker._heartbeat()

    assert worker.messaging_queue_depth.labels(status="accepted")._value.get() == 7
    assert redis.value is not None and "recovery_at" in redis.value


@pytest.mark.asyncio
async def test_worker_health_requires_heartbeat_and_recovery_progress(monkeypatch):
    class Redis:
        def __init__(self, payload):
            self.payload = payload

        async def scan_iter(self, match=None):
            assert match == "ga:messaging:worker:health:*"
            yield "ga:messaging:worker:health:replica"

        async def get(self, _key):
            return self.payload

    def install(payload):
        monkeypatch.setattr("backend.core.cache.get_redis_client", lambda: Redis(payload))

    current = datetime.now(UTC)
    recent = {
        "heartbeat_at": current.isoformat(),
        "recovery_at": current.isoformat(),
        "claim_at": current.isoformat(),
    }
    install(json.dumps(recent))
    assert await messaging_router._worker_healthy() is True

    stale = {
        "heartbeat_at": current.isoformat(),
        "recovery_at": (current - timedelta(hours=1)).isoformat(),
    }
    install(json.dumps(stale))
    assert await messaging_router._worker_healthy() is False

    # Legacy heartbeat-only values do not prove maintenance progress.
    install(current.isoformat())
    assert await messaging_router._worker_healthy() is False
