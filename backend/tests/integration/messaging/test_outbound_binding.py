"""Owner request IDs remain bound to the reviewed phone across relinks."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from backend.modules.messaging import service
from backend.modules.messaging.models import MessagingJob, MessagingOutboundRequest, now
from backend.tests.factories.messaging import seed_account
from fastapi import HTTPException
from sqlalchemy import delete, func, select

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_exact_retry_returns_original_job_after_relink(messaging_db):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    request_id = str(uuid4())
    binding_id = f"{link.id}:{link.binding_epoch}"
    original = await service.queue_outbound(
        db,
        user_id=link.user_id,
        provider="telegram",
        text="hello",
        request_id=request_id,
        binding_id=binding_id,
    )
    link.binding_epoch += 1
    link.address = "32479999999"
    await db.commit()

    retry = await service.queue_outbound(
        db,
        user_id=link.user_id,
        provider="telegram",
        text="hello",
        request_id=request_id,
        binding_id=binding_id,
    )
    assert retry.id == original.id
    assert retry.recipient_address != link.address
    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 1


async def test_stale_binding_and_changed_payload_never_send_to_new_phone(messaging_db):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    old_binding = f"{link.id}:{link.binding_epoch}"
    request_id = str(uuid4())
    await service.queue_outbound(
        db,
        user_id=link.user_id,
        provider="telegram",
        text="hello",
        request_id=request_id,
        binding_id=old_binding,
    )
    link.binding_epoch += 1
    link.address = "32479999999"
    await db.commit()
    user_id = link.user_id
    new_binding = f"{link.id}:{link.binding_epoch}"
    for text, binding, provider in (
        ("changed", old_binding, "telegram"),
        ("hello", new_binding, "telegram"),
        ("hello", old_binding, "whatsapp"),
    ):
        with pytest.raises(HTTPException) as error:
            await service.queue_outbound(
                db,
                user_id=user_id,
                provider=provider,
                text=text,
                request_id=request_id,
                binding_id=binding,
            )
        assert error.value.status_code == 409
        await db.rollback()
    with pytest.raises(HTTPException) as stale:
        await service.queue_outbound(
            db,
            user_id=user_id,
            provider="telegram",
            text="new",
            request_id=str(uuid4()),
            binding_id=old_binding,
        )
    assert stale.value.status_code == 409
    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 1


async def test_simultaneous_identical_owner_requests_create_one_job(messaging_db):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    request_id = str(uuid4())
    binding_id = f"{link.id}:{link.binding_epoch}"
    ready = asyncio.Barrier(2)

    async def enqueue():
        async with sessions() as session:
            await ready.wait()
            return await service.queue_outbound(
                session,
                user_id=link.user_id,
                provider="telegram",
                text="hello",
                request_id=request_id,
                binding_id=binding_id,
            )

    first, second = await asyncio.wait_for(asyncio.gather(enqueue(), enqueue()), 5)
    assert first.id == second.id
    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 1


async def test_retained_request_never_targets_new_phone_after_job_cleanup(messaging_db):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    request_id = str(uuid4())
    binding_id = f"{link.id}:{link.binding_epoch}"
    original = await service.queue_outbound(
        db,
        user_id=link.user_id,
        provider="telegram",
        text="hello",
        request_id=request_id,
        binding_id=binding_id,
    )
    await db.execute(delete(MessagingJob).where(MessagingJob.id == original.id))
    link.binding_epoch += 1
    link.address = "32479999999"
    await db.commit()
    with pytest.raises(HTTPException) as error:
        await service.queue_outbound(
            db,
            user_id=link.user_id,
            provider="telegram",
            text="hello",
            request_id=request_id,
            binding_id=binding_id,
        )
    assert error.value.status_code == 409
    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 0


async def test_expired_request_record_is_cleaned_up(messaging_db):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    request_id = str(uuid4())
    await service.queue_outbound(
        db,
        user_id=link.user_id,
        provider="telegram",
        text="hello",
        request_id=request_id,
        binding_id=f"{link.id}:{link.binding_epoch}",
    )
    record = await db.get(MessagingOutboundRequest, (link.user_id, request_id))
    assert record is not None
    record.expires_at = now() - timedelta(seconds=1)
    await db.commit()

    assert (await service.cleanup(db))["outbound_requests"] == 1
    assert await db.get(MessagingOutboundRequest, (link.user_id, request_id)) is None


async def test_request_lookup_is_owner_scoped(messaging_db):
    db, _ = messaging_db
    first, _ = await seed_account(db)
    second, _ = await seed_account(db, "2")
    second_user = second.user_id
    second_id = second.id
    second_binding = f"{second.id}:{second.binding_epoch}"
    request_id = str(uuid4())
    await service.queue_outbound(
        db,
        user_id=first.user_id,
        provider="telegram",
        text="first",
        request_id=request_id,
        binding_id=f"{first.id}:{first.binding_epoch}",
    )
    with pytest.raises(HTTPException) as error:
        await service.queue_outbound(
            db,
            user_id=second_user,
            provider="telegram",
            text="first",
            request_id=request_id,
            binding_id=f"{first.id}:{first.binding_epoch}",
        )
    assert error.value.status_code == 409
    await db.rollback()
    own = await service.queue_outbound(
        db,
        user_id=second_user,
        provider="telegram",
        text="second",
        request_id=request_id,
        binding_id=second_binding,
    )
    assert own.link_id == second_id
    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 2
