"""P0-04: the shared gate must not authorize a stale destination or lose known success."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.modules.messaging import service, worker
from backend.modules.messaging.models import MessagingJob, now
from backend.modules.messaging.providers import DeliveryError, DeliveryResult
from backend.tests.factories.messaging import seed_account

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def queued_outbound(db, link):
    return await service.queue_outbound(
        db,
        user_id=link.user_id,
        provider="telegram",
        text="approved text",
        request_id=str(uuid4()),
        binding_id=f"{link.id}:{link.binding_epoch}",
    )


async def test_revocation_during_slow_gate_prevents_provider_io(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await queued_outbound(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()
    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow_gate(_provider):
        entered.set()
        await release.wait()

    provider = AsyncMock()
    monkeypatch.setattr(worker, "admit_send", slow_gate)
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))
    task = asyncio.create_task(worker.send(object(), *claim))
    await asyncio.wait_for(entered.wait(), 3)
    try:
        async with sessions() as revoker:
            await service.revoke(revoker, link.user_id, "telegram")
    finally:
        release.set()
    await asyncio.wait_for(task, 3)

    provider.assert_not_awaited()
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "cancelled"
    assert fresh.send_token is None


async def test_gate_denial_defers_without_consuming_delivery_attempt(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await queued_outbound(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()
    provider = AsyncMock()
    monkeypatch.setattr(
        worker,
        "admit_send",
        AsyncMock(
            side_effect=DeliveryError(
                "provider_rate_limited", retryable=True, retry_after_seconds=1
            )
        ),
    )
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))

    await worker.send(object(), *claim)

    provider.assert_not_awaited()
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "ready_to_send"
    assert fresh.delivery_status is None
    assert fresh.error == "provider_rate_limited"
    assert fresh.claim_token is None and fresh.lease_expires_at is None
    assert fresh.send_token is None
    assert fresh.attempt_count == 0
    assert fresh.delivery_attempt_count == 0
    assert fresh.admission_deferrals == 1
    assert fresh.next_attempt_at > now()


@pytest.mark.parametrize(
    ("denial", "error"),
    [
        (
            DeliveryError(
                "provider_unavailable",
                retryable=True,
                retry_after_seconds=settings.MESSAGING_MAX_QUEUE_AGE_SECONDS + 5,
            ),
            "retry_after_exceeds_queue_age",
        ),
        (DeliveryError("provider_disabled"), "provider_disabled"),
    ],
)
async def test_gate_denial_beyond_deadline_or_permanent_fails_safely(
    messaging_db, monkeypatch, denial, error
):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await queued_outbound(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()
    provider = AsyncMock()
    monkeypatch.setattr(worker, "admit_send", AsyncMock(side_effect=denial))
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))

    await worker.send(object(), *claim)

    provider.assert_not_awaited()
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed" and fresh.error == error
    assert fresh.delivery_status is None
    assert fresh.admission_deferrals == 1


async def test_known_acceptance_survives_circuit_and_metric_failure(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await queued_outbound(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()

    async def deliver(_client, _address, _text, _credentials):
        return DeliveryResult("remote-message", now())

    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=deliver))
    monkeypatch.setattr(
        worker,
        "record_send_result",
        AsyncMock(side_effect=RuntimeError("redis unavailable")),
    )

    await worker.send(object(), *claim)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "accepted"
    assert fresh.provider_message_id == "remote-message"
    assert fresh.provider_accepted_at is not None
    # Outbound work enters at ready_to_send: no generation attempt is charged.
    assert fresh.generation_attempt_count == 0
    assert fresh.delivery_attempt_count == 1
    assert fresh.attempt_count == 1


async def test_acceptance_persistence_retries_without_repeating_provider_call(
    messaging_db, monkeypatch
):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    await queued_outbound(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()
    provider_calls = 0

    async def deliver(_client, _address, _text, _credentials):
        nonlocal provider_calls
        provider_calls += 1
        return DeliveryResult("remote-message", now())

    persist = AsyncMock(side_effect=[RuntimeError("db down"), RuntimeError("db down"), None])
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=deliver))
    monkeypatch.setattr(worker, "record_send_result", AsyncMock())
    monkeypatch.setattr(worker, "_record_success", persist)

    await worker.send(object(), *claim)

    assert provider_calls == 1
    assert persist.await_count == worker.ACCEPTANCE_PERSIST_ATTEMPTS
    assert {call.args[1] for call in persist.await_args_list} == {claim[1]}


async def test_timeout_uncertainty_survives_circuit_failure(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await queued_outbound(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()

    async def timeout(_client, _address, _text, _credentials):
        raise TimeoutError

    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=timeout))
    monkeypatch.setattr(
        worker,
        "record_send_result",
        AsyncMock(side_effect=RuntimeError("redis unavailable")),
    )

    await worker.send(object(), *claim)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "uncertain"
    assert fresh.delivery_status == "uncertain"
    assert fresh.provider_message_id is None
    assert fresh.send_token == claim[1]
    assert fresh.generation_attempt_count == 0
    assert fresh.delivery_attempt_count == 1
    assert fresh.attempt_count == 1


async def test_cancellation_after_authorization_leaves_uncertain_semantics(
    messaging_db, monkeypatch
):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await queued_outbound(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()

    async def cancelled(_client, _address, _text, _credentials):
        raise asyncio.CancelledError

    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=cancelled))

    with pytest.raises(asyncio.CancelledError):
        await worker.send(object(), *claim)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "sending"
    assert fresh.send_token == claim[1]
    fresh.lease_expires_at = now() - timedelta(seconds=1)
    await db.commit()
    async with sessions() as recovery:
        await worker._recover_expired(recovery)
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "uncertain" and fresh.delivery_status == "uncertain"
