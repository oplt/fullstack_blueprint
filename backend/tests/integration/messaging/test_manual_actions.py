"""P2-01: owner-scoped resend and cancellation behind independent flags."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.modules.messaging import service
from backend.modules.messaging.models import MessagingJob, now
from backend.tests.factories.messaging import seed_account
from fastapi import HTTPException
from sqlalchemy import func, select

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
    assert (
        await db.scalar(
            select(func.count())
            .select_from(MessagingJob)
            .where(MessagingJob.parent_job_id == "original")
        )
        == 1
    )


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


async def test_resend_is_a_distinct_idempotent_action_from_ordinary_send(messaging_db, monkeypatch):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    db.add(failed_job(link))
    await db.commit()
    monkeypatch.setattr(settings, "MESSAGING_RESEND_ENABLED", True)
    request_id = str(uuid4())
    binding = f"{link.id}:{link.binding_epoch}"
    await service.queue_outbound(
        db,
        user_id=link.user_id,
        provider="telegram",
        text="private original",
        request_id=request_id,
        binding_id=binding,
    )

    with pytest.raises(HTTPException) as collision:
        await service.resend_message(
            db,
            user_id=link.user_id,
            job_id="original",
            request_id=request_id,
            binding_id=binding,
            acknowledge_duplicate=True,
        )

    assert collision.value.status_code == 409
    assert (
        await db.scalar(
            select(func.count())
            .select_from(MessagingJob)
            .where(MessagingJob.parent_job_id.is_not(None))
        )
        == 0
    )


async def test_same_text_resend_is_bound_to_its_parent(messaging_db, monkeypatch):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    first = failed_job(link, suffix="parent-a")
    second = failed_job(link, suffix="parent-b")
    db.add_all([first, second])
    await db.commit()
    monkeypatch.setattr(settings, "MESSAGING_RESEND_ENABLED", True)
    binding = f"{link.id}:{link.binding_epoch}"
    request_id = str(uuid4())

    child = await service.resend_message(
        db,
        user_id=link.user_id,
        job_id=first.id,
        request_id=request_id,
        binding_id=binding,
        acknowledge_duplicate=True,
    )
    with pytest.raises(HTTPException) as collision:
        await service.resend_message(
            db,
            user_id=link.user_id,
            job_id=second.id,
            request_id=request_id,
            binding_id=binding,
            acknowledge_duplicate=True,
        )
    assert collision.value.status_code == 409

    other = await service.resend_message(
        db,
        user_id=link.user_id,
        job_id=second.id,
        request_id=str(uuid4()),
        binding_id=binding,
        acknowledge_duplicate=True,
    )
    assert child.id != other.id
    assert {child.parent_job_id, other.parent_job_id} == {first.id, second.id}


async def test_exact_resend_retry_survives_parent_status_change(messaging_db, monkeypatch):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    original = failed_job(link)
    db.add(original)
    await db.commit()
    monkeypatch.setattr(settings, "MESSAGING_RESEND_ENABLED", True)
    request_id = str(uuid4())
    binding = f"{link.id}:{link.binding_epoch}"

    child = await service.resend_message(
        db,
        user_id=link.user_id,
        job_id=original.id,
        request_id=request_id,
        binding_id=binding,
        acknowledge_duplicate=True,
    )
    original.status = "accepted"
    await db.commit()

    retry = await service.resend_message(
        db,
        user_id=link.user_id,
        job_id=original.id,
        request_id=request_id,
        binding_id=binding,
        acknowledge_duplicate=True,
    )
    assert retry.id == child.id


async def test_exact_resend_retry_survives_relink_but_new_binding_is_rejected(
    messaging_db, monkeypatch
):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    original = failed_job(link)
    db.add(original)
    await db.commit()
    monkeypatch.setattr(settings, "MESSAGING_RESEND_ENABLED", True)
    request_id = str(uuid4())
    binding = f"{link.id}:{link.binding_epoch}"
    child = await service.resend_message(
        db,
        user_id=link.user_id,
        job_id=original.id,
        request_id=request_id,
        binding_id=binding,
        acknowledge_duplicate=True,
    )
    link.binding_epoch += 1
    link.address = "32479999999"
    await db.commit()

    retry = await service.resend_message(
        db,
        user_id=link.user_id,
        job_id=original.id,
        request_id=request_id,
        binding_id=binding,
        acknowledge_duplicate=True,
    )
    assert retry.id == child.id

    with pytest.raises(HTTPException) as changed:
        await service.resend_message(
            db,
            user_id=link.user_id,
            job_id=original.id,
            request_id=request_id,
            binding_id=f"{link.id}:{link.binding_epoch}",
            acknowledge_duplicate=True,
        )
    assert changed.value.status_code == 409


async def test_exact_resend_retry_after_parent_deletion_fails_without_new_child(
    messaging_db, monkeypatch
):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    original = failed_job(link)
    db.add(original)
    await db.commit()
    monkeypatch.setattr(settings, "MESSAGING_RESEND_ENABLED", True)
    request_id = str(uuid4())
    binding = f"{link.id}:{link.binding_epoch}"
    child = await service.resend_message(
        db,
        user_id=link.user_id,
        job_id=original.id,
        request_id=request_id,
        binding_id=binding,
        acknowledge_duplicate=True,
    )
    await db.execute(MessagingJob.__table__.delete().where(MessagingJob.id == original.id))
    await db.commit()

    with pytest.raises(HTTPException) as gone:
        await service.resend_message(
            db,
            user_id=link.user_id,
            job_id=original.id,
            request_id=request_id,
            binding_id=binding,
            acknowledge_duplicate=True,
        )
    assert gone.value.status_code == 409
    assert await db.get(MessagingJob, child.id) is not None
    assert (
        await db.scalar(
            select(func.count())
            .select_from(MessagingJob)
            .where(MessagingJob.parent_job_id.is_(None))
        )
        == 1
    )


async def test_concurrent_exact_resend_retries_create_one_child(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    original = failed_job(link)
    db.add(original)
    await db.commit()
    monkeypatch.setattr(settings, "MESSAGING_RESEND_ENABLED", True)
    request_id = str(uuid4())
    binding = f"{link.id}:{link.binding_epoch}"
    ready = asyncio.Barrier(2)

    async def retry():
        async with sessions() as session:
            await ready.wait()
            return await service.resend_message(
                session,
                user_id=link.user_id,
                job_id=original.id,
                request_id=request_id,
                binding_id=binding,
                acknowledge_duplicate=True,
            )

    first, second = await asyncio.wait_for(asyncio.gather(retry(), retry()), 5)
    assert first.id == second.id
    assert (
        await db.scalar(
            select(func.count())
            .select_from(MessagingJob)
            .where(MessagingJob.parent_job_id == original.id)
        )
        == 1
    )
