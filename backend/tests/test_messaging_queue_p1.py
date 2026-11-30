"""Real PostgreSQL queue query-count regression with retained terminal history."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event, insert
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.core.config import settings
from backend.modules.identity.models import User
from backend.modules.messaging import service, worker
from backend.modules.messaging.installations import ResolvedInstallation
from backend.modules.messaging.models import MessagingJob, MessagingLink, now
from backend.modules.messaging.providers import Incoming, ProviderCredentials
from backend.tests.test_evaluation_run_item_migration import migrated_db

__all__ = ["migrated_db"]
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
        assert len(statements) == 5
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)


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
    monkeypatch.setattr(service, "ensure_external_delivery_allowed", lambda: None)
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
                )
                return 200
            except HTTPException as exc:
                await session.rollback()
                return exc.status_code

    assert sorted(await asyncio.gather(enqueue("telegram"), enqueue("whatsapp"))) == [200, 429]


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
