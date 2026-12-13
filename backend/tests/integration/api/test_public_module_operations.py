"""Public operations retain authorization scope and the caller's transaction."""

from dataclasses import FrozenInstanceError

import pytest
from backend.core.audit.repository import AuditRepository
from backend.modules.admin.service import AdminService
from backend.modules.events.models import OutboxEvent
from backend.modules.identity.models import User
from backend.modules.identity.organizations.models import Organization, OrganizationMember
from backend.modules.identity.public import get_account, get_principal, organization_role
from backend.modules.speech.models import SpeechRecording, SpeechTranscript
from backend.modules.speech.public import SpeechAccess
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_principal_snapshot_refreshes_revoked_account(migrated_db):
    _, db = migrated_db
    user = User(id="owner", email="owner@example.test", password_hash="private", is_active=True)
    db.add(user)
    await db.commit()
    snapshot = await get_principal(db, "owner")
    assert snapshot is not None and snapshot.is_active
    assert not hasattr(snapshot, "password_hash")
    with pytest.raises(FrozenInstanceError):
        snapshot.is_active = False
    async with AsyncSession(db.bind) as other:
        await other.execute(update(User).where(User.id == "owner").values(is_active=False))
        await other.commit()
    fresh = await get_principal(db, "owner", refresh=True, for_update=True)
    assert fresh is not None and not fresh.is_active
    assert snapshot.is_active
    assert await get_principal(db, "unknown") is None


@pytest.mark.asyncio
async def test_organization_role_and_speech_reads_require_exact_scope(migrated_db):
    _, db = migrated_db
    db.add(User(id="owner", email="owner@example.test", password_hash="private"))
    await db.flush()
    db.add(Organization(id="org", owner_id="owner", name="Organization", slug="org"))
    await db.flush()
    db.add(OrganizationMember(organization_id="org", user_id="owner", role="member"))
    db.add(SpeechRecording(id="recording", user_id="owner", organization_id="org", mode="meeting"))
    await db.flush()
    db.add(SpeechTranscript(id="transcript", recording_id="recording", text="private", version=1))
    await db.commit()
    assert await organization_role(db, "org", "owner") == "member"
    assert await organization_role(db, "org", "stranger") is None
    assert await organization_role(db, "other", "owner") is None
    access = SpeechAccess(db)
    assert await access.get_recording("recording", "owner", organization_id=None) is None
    assert await access.get_recording("recording", "stranger", organization_id="org") is None
    assert await access.get_transcript_for_user("transcript", "owner", organization_id=None) is None
    recording = await access.get_recording("recording", "owner", organization_id="org")
    transcript = await access.get_transcript_for_user("transcript", "owner", organization_id="org")
    assert recording is not None and recording.id == "recording"
    assert transcript is not None and transcript.text == "private"
    assert not hasattr(recording, "_sa_instance_state")
    assert not await access.cancel_capture("recording", "stranger")


@pytest.mark.asyncio
async def test_admin_status_audit_and_event_rollback_together(migrated_db, monkeypatch):
    _, db = migrated_db
    db.add_all(
        [
            User(id="admin", email="admin@example.test", password_hash="private", is_admin=True),
            User(id="member", email="member@example.test", password_hash="private"),
        ]
    )
    await db.commit()
    original_commit = db.commit

    async def fail_commit():
        await db.flush()
        raise RuntimeError("commit unavailable")

    monkeypatch.setattr(db, "commit", fail_commit)
    with pytest.raises(RuntimeError, match="commit unavailable"):
        await AdminService(db).update_user_status(
            user_id="member", admin_id="admin", is_active=False
        )
    await db.rollback()
    member = await get_account(db, "member")
    assert member is not None and member.is_active
    assert await db.scalar(select(func.count()).select_from(OutboxEvent)) == 0
    assert await AuditRepository(db).list_recent(limit=100) == []
    monkeypatch.setattr(db, "commit", original_commit)
    changed = await AdminService(db).update_user_status(
        user_id="member", admin_id="admin", is_active=False
    )
    assert changed is not None and not changed.is_active
    assert not hasattr(changed, "password_hash")
    assert await db.scalar(select(func.count()).select_from(OutboxEvent)) == 1
    assert len(await AuditRepository(db).list_recent(limit=100)) == 1
