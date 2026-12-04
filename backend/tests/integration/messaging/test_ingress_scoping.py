"""P0-05: ingress dedupe is account-scoped and locks never span owners."""

import asyncio
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.modules.identity.models import User
from backend.modules.messaging import service
from backend.modules.messaging.installations import ResolvedInstallation
from backend.modules.messaging.models import (
    MessagingInbox,
    MessagingInstallation,
    MessagingJob,
    MessagingLink,
    now,
)
from backend.modules.messaging.providers import Incoming, NormalizedBatch, ProviderCredentials
from backend.tests.factories.messaging import seed_account
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_explicit_account_does_not_collide_with_legacy_inbox(messaging_db):
    db, _ = messaging_db
    first, bot1 = await seed_account(db)
    second, bot2 = await seed_account(db, "2")
    db.add(
        MessagingInbox(
            id="legacy-update-42",
            provider="telegram",
            installation_scope="legacy",
            event_key="42",
            outcome="accepted",
        )
    )
    await db.commit()

    for link, bot in ((first, bot1), (second, bot2)):
        event = Incoming("telegram", link.address, "42", "hello", now())
        result = await service.ingest_events(db, bot, NormalizedBatch(events=[event]))
        # The historical sentinel row belongs to the legacy account, not to
        # either verified bot, so it must not suppress this legitimate event.
        assert result.accepted == 1 and result.duplicates == 0

    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 2


async def test_legacy_singleton_still_deduplicates_its_legacy_rows(messaging_db):
    db, _ = messaging_db
    db.add(User(id="legacy-owner", email="legacy@example.test", password_hash="x"))  # noqa: S106
    db.add(
        MessagingLink(
            id="legacy-link",
            user_id="legacy-owner",
            provider="telegram",
            address="32470000099",
            installation_id=None,
            installation_scope="12345",
            status="active",
            generation=0,
            binding_epoch=0,
            last_inbound_at=now(),
        )
    )
    db.add(
        MessagingInbox(
            id="legacy-event",
            provider="telegram",
            installation_scope="legacy",
            event_key="7",
            outcome="accepted",
        )
    )
    await db.commit()
    credentials = ProviderCredentials(
        telegram_token="12345:" + "x" * 32,
        telegram_webhook_secret="legacy-secret",  # noqa: S106 - test secret
    )
    resolved = ResolvedInstallation("telegram", None, credentials, "legacy-secret", "")
    event = Incoming("telegram", "32470000099", "7", "hello", now())

    result = await service.ingest_events(db, resolved, NormalizedBatch(events=[event]))

    assert result.duplicates == 1 and result.accepted == 0


async def test_stale_installation_snapshot_is_ignored_without_job(messaging_db):
    db, _ = messaging_db
    link, bot = await seed_account(db)
    installation = await db.get(MessagingInstallation, link.installation_id)
    installation.generation += 1
    await db.commit()
    event = Incoming("telegram", link.address, "stale-generation", "hello", now())

    result = await service.ingest_events(db, bot, NormalizedBatch(events=[event]))

    assert result.ignored == 1 and result.accepted == 0
    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 0
    outcome = await db.scalar(
        select(MessagingInbox.outcome).where(MessagingInbox.event_key == "stale-generation")
    )
    assert outcome == "ignored"


async def test_batch_partial_failure_keeps_committed_events_replayable(messaging_db, monkeypatch):
    db, _ = messaging_db
    link, bot = await seed_account(db)
    monkeypatch.setattr(settings, "MESSAGING_GLOBAL_PENDING_LIMIT", 1)
    events = [
        Incoming("telegram", link.address, "partial-1", "one", now()),
        Incoming("telegram", link.address, "partial-2", "two", now()),
    ]

    with pytest.raises(HTTPException) as saturated:
        await service.ingest_events(db, bot, NormalizedBatch(events=events))
    assert saturated.value.status_code == 503
    await db.rollback()
    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 1

    monkeypatch.setattr(settings, "MESSAGING_GLOBAL_PENDING_LIMIT", 100)
    replay = await service.ingest_events(db, bot, NormalizedBatch(events=events))

    assert replay.accepted == 1 and replay.duplicates == 1
    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 2


async def test_replayed_unlink_cannot_revoke_new_binding(messaging_db):
    db, _ = messaging_db
    link, bot = await seed_account(db)
    unlink = Incoming("telegram", link.address, "unlink-once", "/unlink confirm", now())
    first = await service.ingest_events(db, bot, NormalizedBatch(events=[unlink]))
    assert first.accepted == 1
    await db.refresh(link)
    assert link.status == "revoked" and link.binding_epoch == 1

    # The owner re-links the same verified phone before the provider replays.
    link.status = "active"
    link.binding_epoch += 1
    await db.commit()

    replay = await service.ingest_events(db, bot, NormalizedBatch(events=[unlink]))

    await db.refresh(link)
    assert replay.duplicates == 1
    assert link.status == "active" and link.binding_epoch == 2


async def test_multi_owner_batch_and_send_do_not_deadlock(messaging_db):
    db, sessions = messaging_db
    first, bot = await seed_account(db)
    db.add(User(id="owner-two", email="owner-two@example.test", password_hash="x"))  # noqa: S106
    second = MessagingLink(
        id="link-two",
        user_id="owner-two",
        provider="telegram",
        installation_id=first.installation_id,
        installation_scope=first.installation_scope,
        address="32470000999",
        status="active",
        generation=first.generation,
        binding_epoch=0,
        last_inbound_at=now(),
    )
    db.add(second)
    await db.commit()
    events = [
        Incoming("telegram", first.address, "owner-a", "a", now()),
        Incoming("telegram", second.address, "owner-b", "b", now()),
    ]

    async def webhook():
        async with sessions() as session:
            await session.execute(text("SET LOCAL lock_timeout = '5s'"))
            return await service.ingest_events(session, bot, NormalizedBatch(events=events))

    async def send():
        async with sessions() as session:
            await session.execute(text("SET LOCAL lock_timeout = '5s'"))
            return await service.queue_outbound(
                session,
                user_id=first.user_id,
                provider="telegram",
                text="outbound",
                request_id=str(uuid4()),
                binding_id=f"{first.id}:{first.binding_epoch}",
            )

    summary, _job = await asyncio.wait_for(asyncio.gather(webhook(), send()), 10)

    assert summary.accepted == 2
    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 3


async def test_active_address_uniqueness_stays_global(messaging_db):
    db, _ = messaging_db
    first, _ = await seed_account(db)
    second, _ = await seed_account(db, "2")
    db.add(
        MessagingLink(
            id="duplicate-address",
            user_id=second.user_id,
            provider=first.provider,
            address=first.address,
            installation_id=second.installation_id,
            installation_scope=second.installation_scope,
            status="active",
            generation=second.generation,
            binding_epoch=0,
            last_inbound_at=now(),
        )
    )
    with pytest.raises(IntegrityError):
        await db.commit()
    await db.rollback()
