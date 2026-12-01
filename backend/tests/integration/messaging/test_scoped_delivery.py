import asyncio
from datetime import timedelta

import pytest
from backend.core.config import settings
from backend.modules.ai.models import AiRun
from backend.modules.messaging import service, worker
from backend.modules.messaging.models import MessagingInbox, MessagingJob, MessagingReceipt, now
from backend.modules.messaging.providers import Incoming, NormalizedBatch, Receipt
from backend.tests.factories.messaging import seed_account
from fastapi import HTTPException
from sqlalchemy import func, select

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_two_bots_share_update_id_without_dedupe_collision(messaging_db):
    db, _ = messaging_db
    first, bot1 = await seed_account(db)
    second, bot2 = await seed_account(db, "2")
    for link, bot in ((first, bot1), (second, bot2)):
        event = Incoming("telegram", link.address, "42", "hello", now())
        assert (await service.ingest_events(db, bot, NormalizedBatch(events=[event]))).accepted == 1
        assert (
            await service.ingest_events(db, bot, NormalizedBatch(events=[event]))
        ).duplicates == 1
    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 2


async def test_parallel_ingest_persists_one_job(messaging_db):
    db, sessions = messaging_db
    link, bot = await seed_account(db)
    event = Incoming("telegram", link.address, "42", "hello", now())

    async def ingest():
        async with sessions() as session:
            return await service.ingest_events(session, bot, NormalizedBatch(events=[event]))

    results = await asyncio.wait_for(asyncio.gather(ingest(), ingest()), 5)
    assert sum(r.accepted for r in results) == 1
    assert sum(r.duplicates for r in results) == 1


async def test_saturated_queue_rejects_webhook_for_replay(messaging_db, monkeypatch):
    db, _ = messaging_db
    link, bot = await seed_account(db)
    monkeypatch.setattr(settings, "MESSAGING_GLOBAL_PENDING_LIMIT", 1)
    first = Incoming("telegram", link.address, "first", "hello", now())
    second = Incoming("telegram", link.address, "second", "again", now())
    assert (await service.ingest_events(db, bot, NormalizedBatch(events=[first]))).accepted == 1

    with pytest.raises(HTTPException) as saturated:
        await service.ingest_events(db, bot, NormalizedBatch(events=[second]))
    assert saturated.value.status_code == 503
    await db.rollback()
    assert await db.scalar(select(func.count()).select_from(MessagingInbox)) == 1


async def seed_sending(db, link):
    job = MessagingJob(
        id="send",
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=link.binding_epoch,
        recipient_address=link.address,
        provider="whatsapp",
        event_key="out:test",
        direction="outbound",
        text="private",
        status="sending",
        claim_token="attempt",  # noqa: S106 - test fencing token
        send_token="attempt",  # noqa: S106 - test fencing token
        lease_expires_at=now() + timedelta(minutes=1),
    )
    db.add(job)
    await db.commit()
    return job


async def test_receipt_before_acceptance_and_late_failure(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    await seed_sending(db, link)
    receipt = Receipt("whatsapp", "remote-message", "read", now())
    await service.ingest_events(db, bot, NormalizedBatch(receipts=[receipt]))
    assert (await db.scalar(select(MessagingReceipt))).applied_at is None
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    await worker._record_success("send", "attempt", "remote-message")
    db.expire_all()
    job = await db.get(MessagingJob, "send")
    assert job.status == "accepted" and job.delivery_status == "read"
    assert job.read_at is not None
    await service.ingest_events(
        db, bot, NormalizedBatch(receipts=[Receipt("whatsapp", "remote-message", "failed", now())])
    )
    await db.refresh(job)
    assert job.delivery_status == "read"
    assert job.error == "delivery_evidence_conflict"


async def test_failure_after_acceptance_does_not_retry_send(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    await seed_sending(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    await worker._record_success("send", "attempt", "remote-message")
    receipt = Receipt("whatsapp", "remote-message", "failed", now())
    await service.ingest_events(db, bot, NormalizedBatch(receipts=[receipt, receipt]))
    job = await db.get(MessagingJob, "send", populate_existing=True)
    assert (job.status, job.delivery_status) == ("accepted", "failed")
    assert await db.scalar(select(func.count()).select_from(MessagingReceipt)) == 1


async def test_late_success_is_fenced_to_original_attempt(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db, provider="whatsapp")
    job = await seed_sending(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    await worker._record_success(job.id, "stale-attempt", "wrong")
    await db.refresh(job)
    assert job.provider_message_id is None
    job.status = "uncertain"
    job.claim_token = None
    await db.commit()
    await worker._record_success(job.id, "attempt", "correct")
    await db.refresh(job)
    assert job.status == "accepted" and job.provider_message_id == "correct"


async def test_concurrent_read_and_delivery_and_foreign_receipt(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    _, foreign = await seed_account(db, "2", provider="whatsapp")
    await seed_sending(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    await worker._record_success("send", "attempt", "remote-message")
    await service.ingest_events(
        db,
        foreign,
        NormalizedBatch(receipts=[Receipt("whatsapp", "remote-message", "failed", now())]),
    )
    assert (
        await db.get(MessagingJob, "send", populate_existing=True)
    ).delivery_status == "accepted"

    async def receipt(status):
        async with sessions() as session:
            await service.ingest_events(
                session,
                bot,
                NormalizedBatch(receipts=[Receipt("whatsapp", "remote-message", status, now())]),
            )

    await asyncio.wait_for(asyncio.gather(receipt("read"), receipt("delivered")), 5)
    job = await db.get(MessagingJob, "send", populate_existing=True)
    assert job.delivery_status == "read" and job.read_at is not None


async def test_unknown_receipts_expire_without_being_applied(messaging_db):
    db, _ = messaging_db
    _, bot = await seed_account(db, provider="whatsapp")
    await service.ingest_events(
        db, bot, NormalizedBatch(receipts=[Receipt("whatsapp", "unknown", "read", now())])
    )
    row = await db.scalar(select(MessagingReceipt))
    assert row.applied_at is None
    row.received_at = now() - timedelta(days=366)
    await db.commit()
    assert (await service.cleanup(db))["receipts"] == 1


async def test_content_retention_deletes_only_tagged_messaging_ai_runs(messaging_db):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    old = now() - timedelta(days=366)
    db.add_all(
        [
            AiRun(
                id="old-messaging-run",
                user_id=link.user_id,
                provider_key="openai_compatible",
                model_name="test",
                origin="messaging",
                created_at=old,
            ),
            AiRun(
                id="old-application-run",
                user_id=link.user_id,
                provider_key="openai_compatible",
                model_name="test",
                origin="application",
                created_at=old,
            ),
        ]
    )
    await db.commit()

    await service.cleanup(db)

    assert await db.get(AiRun, "old-messaging-run") is None
    assert await db.get(AiRun, "old-application-run") is not None


async def test_dedupe_retention_covers_accepted_replay_window(messaging_db, monkeypatch):
    db, _ = messaging_db
    monkeypatch.setattr(settings, "MESSAGING_DEDUPE_RETENTION_DAYS", 1)
    monkeypatch.setattr(settings, "MESSAGING_EVENT_MAX_AGE_SECONDS", 3 * 86_400)
    db.add(
        MessagingInbox(
            id="replay-window",
            provider="telegram",
            installation_scope="legacy",
            event_key="old-event",
            outcome="accepted",
            received_at=now() - timedelta(days=2),
        )
    )
    await db.commit()

    assert (await service.cleanup(db))["inbox"] == 0
    row = await db.get(MessagingInbox, "replay-window")
    row.received_at = now() - timedelta(days=4)
    await db.commit()
    assert (await service.cleanup(db))["inbox"] == 1


async def test_phone_unlink_requires_exact_confirmation_and_is_idempotent(messaging_db):
    db, _ = messaging_db
    link, bot = await seed_account(db)
    wrong = Incoming("telegram", link.address, "wrong-confirmation", "/unlink CONFIRM", now())
    await service.ingest_events(db, bot, NormalizedBatch(events=[wrong]))
    await db.refresh(link)
    assert link.status == "active"

    confirmed = Incoming("telegram", link.address, "exact-confirmation", "/unlink confirm", now())
    first = await service.ingest_events(db, bot, NormalizedBatch(events=[confirmed]))
    replay = await service.ingest_events(db, bot, NormalizedBatch(events=[confirmed]))
    await db.refresh(link)
    assert first.accepted == 1 and replay.duplicates == 1
    assert link.status == "revoked"
