"""P2-01: owner-scoped resend and cancellation behind independent flags."""

from datetime import timedelta
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.modules.messaging import service
from backend.modules.messaging.models import MessagingJob, now
from backend.tests.factories.messaging import seed_account
from fastapi import HTTPException

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


def failed_job(link, *, status="uncertain", suffix="original"):
    return MessagingJob(
        id=suffix,
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=link.binding_epoch,
        recipient_address=link.address,
        provider=link.provider,
        event_key=suffix,
        direction="outbound",
        text="private original",
        status=status,
        delivery_status="uncertain" if status == "uncertain" else "failed",
        deadline_at=now() + timedelta(hours=1),
        next_attempt_at=now(),
    )


async def test_resend_is_disabled_by_default(messaging_db):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    db.add(failed_job(link))
    await db.commit()

    with pytest.raises(HTTPException) as disabled:
        await service.resend_message(
            db,
            user_id=link.user_id,
            job_id="original",
            request_id=str(uuid4()),
            binding_id=f"{link.id}:{link.binding_epoch}",
            acknowledge_duplicate=True,
        )

    assert disabled.value.status_code == 403


async def test_resend_creates_new_job_only_for_same_binding(messaging_db, monkeypatch):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    db.add(failed_job(link))
    await db.commit()
    monkeypatch.setattr(settings, "MESSAGING_RESEND_ENABLED", True)
    request_id = str(uuid4())
    binding = f"{link.id}:{link.binding_epoch}"

    created = await service.resend_message(
        db,
        user_id=link.user_id,
        job_id="original",
        request_id=request_id,
        binding_id=binding,
        acknowledge_duplicate=True,
    )

    assert created.id != "original"
    assert created.parent_job_id == "original"
    assert created.text == "private original"
    assert created.recipient_address == link.address
    original = await db.get(MessagingJob, "original", populate_existing=True)
    assert original.status == "uncertain"

    duplicate = await service.resend_message(
        db,
        user_id=link.user_id,
        job_id="original",
        request_id=request_id,
        binding_id=binding,
        acknowledge_duplicate=True,
    )
    assert duplicate.id == created.id


async def test_resend_rejects_changed_binding_and_wrong_owner(messaging_db, monkeypatch):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    other, _ = await seed_account(db, "2")
    db.add(failed_job(link))
    await db.commit()
    monkeypatch.setattr(settings, "MESSAGING_RESEND_ENABLED", True)

    with pytest.raises(HTTPException) as wrong_owner:
        await service.resend_message(
            db,
            user_id=other.user_id,
            job_id="original",
            request_id=str(uuid4()),
            binding_id=f"{link.id}:{link.binding_epoch}",
            acknowledge_duplicate=True,
        )
    assert wrong_owner.value.status_code == 404

    link.binding_epoch += 1
    link.address = "32479999999"
    await db.commit()
    with pytest.raises(HTTPException) as changed:
        await service.resend_message(
            db,
            user_id=link.user_id,
            job_id="original",
            request_id=str(uuid4()),
            binding_id=f"{link.id}:{link.binding_epoch}",
            acknowledge_duplicate=True,
        )
    assert changed.value.status_code == 409


async def test_cancel_fences_unsent_job_but_not_sending(messaging_db, monkeypatch):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    pending = failed_job(link, status="pending", suffix="pending")
    sending = failed_job(link, status="sending", suffix="sending")
    sending.claim_token = "token"  # noqa: S105
    sending.send_token = "token"  # noqa: S105
    sending.lease_expires_at = now() + timedelta(minutes=1)
    db.add_all([pending, sending])
    await db.commit()
    monkeypatch.setattr(settings, "MESSAGING_CANCEL_ENABLED", True)

    cancelled = await service.cancel_message(db, user_id=link.user_id, job_id="pending")
    assert cancelled.status == "cancelled"
    assert cancelled.error == "cancelled_by_owner"

    with pytest.raises(HTTPException) as unsafe:
        await service.cancel_message(db, user_id=link.user_id, job_id="sending")
    assert unsafe.value.status_code == 409
