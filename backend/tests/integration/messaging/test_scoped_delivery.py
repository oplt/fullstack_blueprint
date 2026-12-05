import asyncio
from datetime import timedelta

import pytest
from backend.core.config import settings
from backend.modules.ai.models import AiRun
from backend.modules.capabilities.models import IntegrationAuditEvent
from backend.modules.identity.models import User
from backend.modules.messaging import service, worker
from backend.modules.messaging.models import (
    MessagingInbox,
    MessagingJob,
    MessagingOutboundRequest,
    MessagingReceipt,
    now,
)
from backend.modules.messaging.providers import Incoming, NormalizedBatch, Receipt
from backend.tests.factories.messaging import seed_account
from fastapi import HTTPException
from sqlalchemy import delete, func, select, text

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
    job = await seed_sending(db, link)
    receipt = Receipt("whatsapp", "remote-message", "read", now(), link.address)
    await service.ingest_events(db, bot, NormalizedBatch(receipts=[receipt]))
    assert (await db.scalar(select(MessagingReceipt))).applied_at is None
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    await worker._record_success("send", "attempt", "remote-message")
    await db.refresh(job)
    assert job.status == "accepted" and job.delivery_status == "read"
    assert job.read_at is not None
    await service.ingest_events(
        db,
        bot,
        NormalizedBatch(
            receipts=[Receipt("whatsapp", "remote-message", "failed", now(), link.address)]
        ),
    )
    await db.refresh(job)
    assert job.delivery_status == "read"
    assert job.error == "delivery_evidence_conflict"


async def test_receipt_ingest_commits_while_matching_job_is_locked(messaging_db):
    db, sessions = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    job = await seed_sending(db, link)
    job.status = "accepted"
    job.provider_message_id = "remote-message"
    await db.commit()

    async with sessions() as locked, sessions() as webhook:
        await locked.execute(
            select(MessagingJob).where(MessagingJob.id == "send").with_for_update()
        )
        await webhook.execute(text("SET LOCAL lock_timeout = '400ms'"))
        try:
            await asyncio.wait_for(
                service.ingest_events(
                    webhook,
                    bot,
                    NormalizedBatch(
                        receipts=[
                            Receipt("whatsapp", "remote-message", "read", now(), link.address)
                        ]
                    ),
                ),
                2,
            )
        finally:
            await locked.rollback()

    receipt = await db.scalar(select(MessagingReceipt))
    assert receipt is not None and receipt.applied_at is None


async def test_acceptance_survives_reconciliation_failure(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    await seed_sending(db, link)
    await service.ingest_events(
        db,
        bot,
        NormalizedBatch(
            receipts=[Receipt("whatsapp", "remote-message", "read", now(), link.address)]
        ),
    )
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    async def fail_reconciliation(_db, _job):
        raise RuntimeError("reconciliation unavailable")

    monkeypatch.setattr(worker, "reconcile_receipts", fail_reconciliation)
    await worker._record_success("send", "attempt", "remote-message")
    job = await db.get(MessagingJob, "send", populate_existing=True)
    assert job.status == "accepted" and job.provider_message_id == "remote-message"
    assert (await db.scalar(select(MessagingReceipt))).applied_at is None

    await db.rollback()
    async with sessions() as repair:
        await service.reconcile_pending_receipts(repair)
        await repair.commit()
    assert (await db.get(MessagingJob, "send", populate_existing=True)).delivery_status == "read"


async def test_duplicate_receipt_acceptance_and_maintenance_converge(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    await seed_sending(db, link)
    receipt = Receipt("whatsapp", "remote-message", "read", now(), link.address)
    await service.ingest_events(db, bot, NormalizedBatch(receipts=[receipt]))
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    ready = asyncio.Barrier(3)

    async def replay():
        async with sessions() as session:
            await session.execute(text("SET LOCAL lock_timeout = '2s'"))
            await ready.wait()
            await service.ingest_events(session, bot, NormalizedBatch(receipts=[receipt]))

    async def accept():
        await ready.wait()
        await worker._record_success("send", "attempt", "remote-message")

    async def maintain():
        async with sessions() as session:
            await session.execute(text("SET LOCAL lock_timeout = '2s'"))
            await ready.wait()
            await service.reconcile_pending_receipts(session)
            await session.commit()
            await service.cleanup(session)

    await asyncio.wait_for(asyncio.gather(replay(), accept(), maintain()), 5)
    async with sessions() as repair:
        await service.reconcile_pending_receipts(repair)
        await repair.commit()
    job = await db.get(MessagingJob, "send", populate_existing=True)
    receipts = (await db.scalars(select(MessagingReceipt))).all()
    assert job.status == "accepted" and job.delivery_status == "read"
    assert len(receipts) == 1 and receipts[0].applied_at is not None


async def test_worker_cleanup_counts_expired_outbound_requests(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    user_id = link.user_id
    record = MessagingOutboundRequest(
        owner_user_id=user_id,
        request_id="expired-request",
        payload_hash="0" * 64,
        expires_at=now() - timedelta(days=1),
    )
    db.add(record)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    errors = []
    monkeypatch.setattr(worker.logger, "exception", lambda *args: errors.append(args))

    await worker._cleanup_loop()

    assert not errors
    db.expire_all()
    assert await db.get(MessagingOutboundRequest, (user_id, "expired-request")) is None


async def test_failure_after_acceptance_does_not_retry_send(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    job = await seed_sending(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    await worker._record_success("send", "attempt", "remote-message")
    receipt = Receipt("whatsapp", "remote-message", "failed", now(), link.address)
    await service.ingest_events(db, bot, NormalizedBatch(receipts=[receipt, receipt]))
    await db.refresh(job)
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
        NormalizedBatch(
            receipts=[Receipt("whatsapp", "remote-message", "failed", now(), link.address)]
        ),
    )
    assert (
        await db.get(MessagingJob, "send", populate_existing=True)
    ).delivery_status == "accepted"

    async def receipt(status):
        async with sessions() as session:
            await service.ingest_events(
                session,
                bot,
                NormalizedBatch(
                    receipts=[Receipt("whatsapp", "remote-message", status, now(), link.address)]
                ),
            )

    await asyncio.wait_for(asyncio.gather(receipt("read"), receipt("delivered")), 5)
    job = await db.get(MessagingJob, "send", populate_existing=True)
    assert job.delivery_status == "read" and job.read_at is not None


async def test_unknown_receipts_expire_without_being_applied(messaging_db):
    db, _ = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    await service.ingest_events(
        db,
        bot,
        NormalizedBatch(receipts=[Receipt("whatsapp", "unknown", "read", now(), link.address)]),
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


async def test_cleanup_preserves_active_messaging_ai_run(messaging_db):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    old = now() - timedelta(days=366)
    db.add_all(
        [
            AiRun(
                id="old-active-run",
                user_id=link.user_id,
                provider_key="openai_compatible",
                model_name="test",
                origin="messaging",
                created_at=old,
            ),
            AiRun(
                id="old-terminal-run",
                user_id=link.user_id,
                provider_key="openai_compatible",
                model_name="test",
                origin="messaging",
                created_at=old,
            ),
            AiRun(
                id="old-other-run",
                user_id=link.user_id,
                provider_key="openai_compatible",
                model_name="test",
                origin="application",
                created_at=old,
            ),
            MessagingJob(
                id="active-reference",
                link_id=link.id,
                installation_id=link.installation_id,
                installation_scope=link.installation_scope,
                installation_generation=link.generation,
                binding_epoch=link.binding_epoch,
                recipient_address=link.address,
                provider=link.provider,
                event_key="active-reference",
                direction="inbound",
                text="active",
                status="generating",
                ai_run_id="old-active-run",
                next_attempt_at=now(),
            ),
            MessagingJob(
                id="terminal-reference",
                link_id=link.id,
                installation_id=link.installation_id,
                installation_scope=link.installation_scope,
                installation_generation=link.generation,
                binding_epoch=link.binding_epoch,
                recipient_address=link.address,
                provider=link.provider,
                event_key="terminal-reference",
                direction="inbound",
                text="terminal",
                status="accepted",
                ai_run_id="old-terminal-run",
                next_attempt_at=now(),
            ),
        ]
    )
    await db.commit()

    await service.cleanup(db)

    assert await db.get(AiRun, "old-active-run") is not None
    assert await db.get(AiRun, "old-terminal-run") is None
    assert await db.get(AiRun, "old-other-run") is not None


async def test_acceptance_audit_is_committed_with_job_state(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db, provider="whatsapp")
    await seed_sending(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    await worker._record_success("send", "attempt", "remote-message")

    event = await db.scalar(
        select(IntegrationAuditEvent).where(
            IntegrationAuditEvent.action == "messaging.message_accepted"
        )
    )
    assert event is not None
    assert event.metadata_json["job_id"] == "send"
    assert "remote-message" not in (event.metadata_json or {})


async def test_owner_deletion_is_isolated_to_their_messaging_data(messaging_db):
    db, _ = messaging_db
    first, _ = await seed_account(db)
    second, _ = await seed_account(db, "2")
    for link in (first, second):
        db.add(
            MessagingJob(
                id=f"delete-{link.id}",
                link_id=link.id,
                installation_id=link.installation_id,
                installation_scope=link.installation_scope,
                installation_generation=link.generation,
                binding_epoch=link.binding_epoch,
                recipient_address=link.address,
                provider=link.provider,
                event_key=f"delete-{link.id}",
                direction="inbound",
                text="private",
                status="accepted",
                next_attempt_at=now(),
            )
        )
    await db.commit()

    await db.execute(delete(User).where(User.id == first.user_id))
    await db.commit()

    assert await db.get(MessagingJob, f"delete-{first.id}") is None
    assert await db.get(MessagingJob, f"delete-{second.id}") is not None


async def test_stop_opts_out_immediately_and_cancels_queued_work(messaging_db):
    db, _ = messaging_db
    link, bot = await seed_account(db)
    db.add(
        MessagingJob(
            id="queued-before-stop",
            link_id=link.id,
            installation_id=link.installation_id,
            installation_scope=link.installation_scope,
            installation_generation=link.generation,
            binding_epoch=link.binding_epoch,
            recipient_address=link.address,
            provider=link.provider,
            event_key="queued-before-stop",
            direction="inbound",
            text="hello",
            status="pending",
            next_attempt_at=now(),
        )
    )
    await db.commit()

    result = await service.ingest_events(
        db,
        bot,
        NormalizedBatch(events=[Incoming("telegram", link.address, "stop-1", "/stop", now())]),
    )

    await db.refresh(link)
    assert result.accepted == 1
    assert link.status == "revoked"
    fresh = await db.get(MessagingJob, "queued-before-stop", populate_existing=True)
    assert fresh.status == "cancelled"
