"""Real PostgreSQL queue query-count regression with retained terminal history."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.modules.identity.models import User
from backend.modules.messaging import service, worker
from backend.modules.messaging.installations import ResolvedInstallation
from backend.modules.messaging.models import MessagingJob, MessagingLink, now
from backend.modules.messaging.providers import Incoming, ProviderCredentials
from fastapi import HTTPException
from sqlalchemy import event, func, insert, select
from sqlalchemy.ext.asyncio import async_sessionmaker

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_idle_claim_does_not_run_recovery_queries(migrated_db, monkeypatch):
    _, db = migrated_db
    await db.execute(
        insert(User), {"id": "queue-owner", "email": "queue@example.test", "password_hash": "x"}
    )
    await db.execute(
        insert(MessagingLink),
        {
            "id": "queue-link",
            "user_id": "queue-owner",
            "provider": "telegram",
            "address": "test",
            "last_inbound_at": now(),
        },
    )
    await db.execute(
        insert(MessagingJob),
        [
            dict(
                link_id="queue-link",
                provider="telegram",
                event_key=f"history:{n}",
                direction="outbound",
                text="test",
                status="accepted",
                created_at=now() - timedelta(days=1),
            )
            for n in range(1000)
        ],
    )
    await db.commit()
    engine = db.bind
    monkeypatch.setattr(worker, "SessionLocal", async_sessionmaker(engine, expire_on_commit=False))
    statements = []

    def capture(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        assert await worker.claim() is None
        assert len(statements) == 1
        assert statements[0].startswith("SELECT")
        statements.clear()
        async with worker.SessionLocal() as session:
            await worker._recover_expired(session)
        # One bounded UPDATE per recovery batch, including the two stale
        # ready_to_send/send_token reconciliation batches.
        assert len(statements) == 10
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)


async def test_recovery_processes_a_bounded_skip_locked_batch(migrated_db):
    _, db = migrated_db
    await db.execute(
        insert(User),
        {"id": "recovery-owner", "email": "recovery@example.test", "password_hash": "x"},
    )
    await db.execute(
        insert(MessagingLink),
        {
            "id": "recovery-link",
            "user_id": "recovery-owner",
            "provider": "telegram",
            "address": "test",
            "last_inbound_at": now(),
        },
    )
    await db.execute(
        insert(MessagingJob),
        [
            dict(
                link_id="recovery-link",
                provider="telegram",
                event_key=f"expired-send:{n}",
                direction="outbound",
                text="test",
                status="sending",
                lease_expires_at=now() - timedelta(minutes=1),
            )
            for n in range(worker.RECOVERY_BATCH_SIZE + 1)
        ],
    )
    await db.commit()

    await worker._recover_expired(db)

    assert (
        await db.scalar(
            select(func.count()).select_from(MessagingJob).where(MessagingJob.status == "uncertain")
        )
        == worker.RECOVERY_BATCH_SIZE
    )
    assert (
        await db.scalar(
            select(func.count()).select_from(MessagingJob).where(MessagingJob.status == "sending")
        )
        == 1
    )


async def test_final_generation_attempt_crash_fails_and_unblocks_binding(migrated_db, monkeypatch):
    _, db = migrated_db
    monkeypatch.setattr(settings, "MESSAGING_MAX_ATTEMPTS", 2)
    await db.execute(
        insert(User), {"id": "final-owner", "email": "final@example.test", "password_hash": "x"}
    )
    await db.execute(
        insert(MessagingLink),
        {
            "id": "final-link",
            "user_id": "final-owner",
            "provider": "telegram",
            "address": "123",
            "last_inbound_at": now(),
        },
    )
    await db.execute(
        insert(MessagingJob),
        [
            dict(
                id="final-stale",
                link_id="final-link",
                provider="telegram",
                event_key="final-stale",
                direction="inbound",
                text="first",
                status="generating",
                attempt_count=2,
                generation_attempt_count=2,
                lease_expires_at=now() - timedelta(seconds=1),
                claim_token=str(uuid4()),
            ),
            dict(
                id="final-next",
                link_id="final-link",
                provider="telegram",
                event_key="final-next",
                direction="inbound",
                text="second",
                status="pending",
                attempt_count=0,
                created_at=now() + timedelta(seconds=1),
            ),
        ],
    )
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", async_sessionmaker(db.bind, expire_on_commit=False))

    async with worker.SessionLocal() as session:
        await worker._recover_expired(session)
    stale = await db.get(MessagingJob, "final-stale", populate_existing=True)
    assert stale.status == "failed"
    assert stale.error == "attempts_exhausted"
    assert stale.claim_token is None
    assert (await worker.claim())[0] == "final-next"


async def test_orphan_ready_to_send_is_terminal_after_recovery(migrated_db, monkeypatch):
    _, db = migrated_db
    await db.execute(
        insert(User), {"id": "orphan-owner", "email": "orphan@example.test", "password_hash": "x"}
    )
    await db.execute(
        insert(MessagingLink),
        {
            "id": "orphan-link",
            "user_id": "orphan-owner",
            "provider": "telegram",
            "address": "123",
            "status": "revoked",
            "last_inbound_at": now(),
        },
    )
    await db.execute(
        insert(MessagingJob),
        dict(
            id="orphan-job",
            link_id="orphan-link",
            provider="telegram",
            event_key="orphan",
            direction="outbound",
            text="hello",
            status="ready_to_send",
            attempt_count=1,
            claim_token=str(uuid4()),
            lease_expires_at=now() - timedelta(seconds=1),
        ),
    )
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", async_sessionmaker(db.bind, expire_on_commit=False))

    async with worker.SessionLocal() as session:
        await worker._recover_expired(session)
    claimed = await worker.claim()
    assert claimed is not None
    assert claimed[0] == "orphan-job"
    assert await worker.generate(*claimed) is False
    orphan = await db.get(MessagingJob, "orphan-job", populate_existing=True)
    assert orphan.status == "failed"
    assert orphan.error == "channel_unavailable"


async def test_daily_quota_is_atomic_across_providers(migrated_db, monkeypatch):
    _, db = migrated_db
    await db.execute(
        insert(User), {"id": "quota-owner", "email": "quota@example.test", "password_hash": "x"}
    )
    await db.execute(
        insert(MessagingLink),
        [
            dict(
                id=f"quota-{provider}",
                user_id="quota-owner",
                provider=provider,
                address="test",
                last_inbound_at=now(),
            )
            for provider in ("telegram", "whatsapp")
        ],
    )
    await db.commit()
    monkeypatch.setattr(service, "ensure_external_delivery_allowed", lambda *_args: None)
    monkeypatch.setattr(service, "configured", lambda _provider: True)
    monkeypatch.setattr(service, "_link_credentials", AsyncMock(return_value=ProviderCredentials()))
    monkeypatch.setattr(service, "_audit", AsyncMock())
    monkeypatch.setattr(settings, "REQUIRE_EMAIL_VERIFICATION", False)
    monkeypatch.setattr(settings, "MESSAGING_ENABLED", True)
    monkeypatch.setattr(settings, "MESSAGING_WHATSAPP_ENABLED", True)
    monkeypatch.setattr(settings, "MESSAGING_PER_OWNER_DAILY_LIMIT", 1)
    sessions = async_sessionmaker(db.bind, expire_on_commit=False)

    async def enqueue(provider):
        async with sessions() as session:
            try:
                await service.queue_outbound(
                    session,
                    user_id="quota-owner",
                    provider=provider,
                    text="approved",
                    request_id=str(uuid4()),
                    binding_id=f"quota-{provider}:0",
                )
                return 200
            except HTTPException as exc:
                await session.rollback()
                return exc.status_code

    assert sorted(await asyncio.gather(enqueue("telegram"), enqueue("whatsapp"))) == [200, 429]


async def test_inbound_owner_budget_spans_providers(migrated_db, monkeypatch):
    _, db = migrated_db
    monkeypatch.setattr(settings, "MESSAGING_PER_OWNER_DAILY_LIMIT", 1)
    await db.execute(
        insert(User),
        {
            "id": "inbound-budget-owner",
            "email": "inbound-budget@example.test",
            "password_hash": "x",
        },
    )
    await db.execute(
        insert(MessagingLink),
        [
            dict(
                id=f"inbound-budget-{provider}",
                user_id="inbound-budget-owner",
                provider=provider,
                address="test",
                last_inbound_at=now(),
            )
            for provider in ("telegram", "whatsapp")
        ],
    )
    await db.commit()
    first = await db.get(MessagingLink, "inbound-budget-telegram")
    await service._enqueue(
        db, first, key="first", direction="inbound", text="one", status="pending"
    )
    await db.commit()
    second = await db.get(MessagingLink, "inbound-budget-whatsapp")

    with pytest.raises(service.CapacityError):
        await service._enqueue(
            db, second, key="second", direction="inbound", text="two", status="pending"
        )


async def test_global_queue_ceiling_rejects_new_work(migrated_db, monkeypatch):
    _, db = migrated_db
    monkeypatch.setattr(settings, "MESSAGING_GLOBAL_PENDING_LIMIT", 1)
    await db.execute(
        insert(User), {"id": "global-owner", "email": "global@example.test", "password_hash": "x"}
    )
    await db.execute(
        insert(MessagingLink),
        {
            "id": "global-link",
            "user_id": "global-owner",
            "provider": "telegram",
            "address": "test",
            "last_inbound_at": now(),
        },
    )
    await db.commit()
    link = await db.get(MessagingLink, "global-link")
    await service._enqueue(db, link, key="first", direction="inbound", text="one", status="pending")
    await db.commit()
    link = await db.get(MessagingLink, "global-link")

    with pytest.raises(HTTPException) as saturated:
        await service._enqueue(
            db, link, key="second", direction="inbound", text="two", status="pending"
        )
    assert saturated.value.status_code == 503


async def test_throttled_inbound_preserves_contact_window(migrated_db, monkeypatch):
    _, db = migrated_db
    db.sync_session.expire_on_commit = False
    monkeypatch.setattr(settings, "REQUIRE_EMAIL_VERIFICATION", False)
    monkeypatch.setattr(settings, "MESSAGING_PER_LINK_PENDING_LIMIT", 1)
    await db.execute(
        insert(User), {"id": "inbound-owner", "email": "inbound@example.test", "password_hash": "x"}
    )
    link = MessagingLink(
        id="inbound-link",
        user_id="inbound-owner",
        provider="telegram",
        address="123456789",
        generation=0,
        status="active",
        last_inbound_at=now() - timedelta(minutes=5),
    )
    db.add(link)
    await db.flush()
    await db.execute(
        insert(MessagingJob),
        dict(
            link_id=link.id,
            provider="telegram",
            event_key="existing",
            direction="inbound",
            text="existing",
            status="pending",
        ),
    )
    await db.commit()
    timestamp = now() - timedelta(seconds=1)
    resolved = ResolvedInstallation(
        provider="telegram",
        installation=None,
        credentials=ProviderCredentials(),
        webhook_secret="",
        verify_token="",
    )
    outcome = await service._ingest_one(
        db,
        resolved,
        Incoming(
            provider="telegram",
            address=link.address,
            event_key="new",
            text="hello",
            timestamp=timestamp,
        ),
    )
    await db.commit()
    await db.refresh(link)
    assert outcome.throttled == 1
    assert link.last_inbound_at == timestamp
