"""Real PostgreSQL pairing expiry and proof-time regression coverage."""

from datetime import timedelta

import pytest
from backend.core.config import settings
from backend.modules.identity.models import User
from backend.modules.messaging import pairing, service
from backend.modules.messaging.models import MessagingInstallation, MessagingPair, now
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import insert

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def seed_pair(db, *, expired=False):
    db.sync_session.expire_on_commit = False
    await db.execute(
        insert(User), {"id": "pair-owner", "email": "pair@example.test", "password_hash": "x"}
    )
    proof_time = now() - timedelta(minutes=3)
    pair = MessagingPair(
        digest="a" * 64,
        user_id="pair-owner",
        provider="whatsapp",
        status="pending_confirmation",
        remote_address="32470000000",
        created_at=proof_time - timedelta(seconds=5),
        provider_event_at=proof_time,
        proof_received_at=proof_time,
        installation_generation=0,
        expires_at=now() + timedelta(seconds=-1 if expired else 120),
    )
    db.add(pair)
    await db.commit()
    return pair, proof_time


async def test_confirmation_preserves_phone_proof_time_and_is_idempotent(migrated_db, monkeypatch):
    _, db = migrated_db
    monkeypatch.setattr(pairing, "ensure_external_delivery_allowed", lambda *_args: None)
    monkeypatch.setattr(settings, "MESSAGING_CREDENTIAL_KEY", SecretStr("x" * 32))
    monkeypatch.setattr(settings, "REQUIRE_EMAIL_VERIFICATION", False)
    monkeypatch.setattr(settings, "MESSAGING_ENABLED", True)
    monkeypatch.setattr(settings, "MESSAGING_WHATSAPP_ENABLED", True)
    pair, proof_time = await seed_pair(db)
    link = await service.confirm_pair(db, pair.user_id, pair.digest)
    assert link.last_inbound_at == proof_time
    replay = await service.confirm_pair(db, pair.user_id, pair.digest)
    assert replay.id == link.id
    await service.cancel_pair(db, pair.user_id, pair.digest)
    assert pair.status == "consumed"


async def test_pending_confirmation_expires(migrated_db):
    _, db = migrated_db
    pair, _ = await seed_pair(db, expired=True)
    result = await service.current_pair(db, pair.user_id, pair.provider)
    assert result is not None
    assert result.status == "expired"


async def test_changed_installation_generation_rejects_confirmation(migrated_db, monkeypatch):
    _, db = migrated_db
    monkeypatch.setattr(pairing, "ensure_external_delivery_allowed", lambda *_args: None)
    monkeypatch.setattr(settings, "REQUIRE_EMAIL_VERIFICATION", False)
    monkeypatch.setattr(settings, "MESSAGING_WHATSAPP_ENABLED", True)
    pair, _ = await seed_pair(db)
    installation = MessagingInstallation(
        id="installed", provider="whatsapp", generation=2, status="active"
    )
    db.add(installation)
    await db.flush()
    pair.installation_id = installation.id
    pair.installation_generation = 1
    await db.commit()
    with pytest.raises(HTTPException) as exc:
        await service.confirm_pair(db, pair.user_id, pair.digest)
    assert exc.value.status_code == 409


async def test_changed_installation_scope_rejects_confirmation(migrated_db, monkeypatch):
    _, db = migrated_db
    monkeypatch.setattr(pairing, "ensure_external_delivery_allowed", lambda *_args: None)
    monkeypatch.setattr(settings, "REQUIRE_EMAIL_VERIFICATION", False)
    monkeypatch.setattr(settings, "MESSAGING_WHATSAPP_ENABLED", True)
    pair, _ = await seed_pair(db)
    installation = MessagingInstallation(
        id="installed-scope",
        provider="whatsapp",
        generation=0,
        account_scope="verified-phone-id",
        status="active",
    )
    db.add(installation)
    await db.flush()
    pair.installation_id = installation.id
    pair.installation_scope = "different-phone-id"
    await db.commit()
    with pytest.raises(HTTPException) as exc:
        await service.confirm_pair(db, pair.user_id, pair.digest)
    assert exc.value.status_code == 409
