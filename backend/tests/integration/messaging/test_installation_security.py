import asyncio
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from backend.modules.identity.models import User
from backend.modules.messaging import installations, service, worker
from backend.modules.messaging.models import MessagingInstallation, MessagingJob, MessagingLink, now
from backend.modules.messaging.providers import DeliveryResult
from backend.tests.factories.messaging import seed_account
from fastapi import HTTPException
from sqlalchemy import select

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


def identity_response(account="100001"):
    return httpx.Response(
        200,
        json={
            "ok": True,
            "result": {"id": int(account), "is_bot": True, "username": "verified_bot"},
        },
    )


async def test_wrong_identity_rotation_keeps_credentials(messaging_db):
    db, _ = messaging_db
    _, resolved = await seed_account(db)
    row = await db.get(MessagingInstallation, resolved.installation_id)
    before = row.encrypted_credentials
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: identity_response("100002"))
    ) as client:
        with pytest.raises(HTTPException) as error:
            await installations.rotate_installation(db, row, resolved.credentials, client=client)
    assert error.value.status_code == 409
    await db.refresh(row)
    assert row.encrypted_credentials == before and row.generation == 1


async def test_legacy_account_cannot_be_duplicated_as_explicit_installation(
    messaging_db, monkeypatch
):
    db, _ = messaging_db
    _, resolved = await seed_account(db)
    monkeypatch.setattr(installations, "env_credentials", lambda _provider: resolved.credentials)
    row = await db.get(MessagingInstallation, resolved.installation_id)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: identity_response())
    ) as client:
        with pytest.raises(HTTPException) as error:
            await installations.create_installation(
                db,
                provider="telegram",
                credentials=resolved.credentials,
                label="duplicate",
                owner_user_id=row.owner_user_id,
                client=client,
            )
    assert error.value.status_code == 409


async def test_parallel_rotation_has_one_winner(messaging_db):
    db, sessions = messaging_db
    _, resolved = await seed_account(db)
    count = 0
    barrier = asyncio.Event()

    async def respond(_request):
        nonlocal count
        count += 1
        if count == 2:
            barrier.set()
        await barrier.wait()
        return identity_response()

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:

        async def rotate():
            async with sessions() as session:
                row = await session.get(MessagingInstallation, resolved.installation_id)
                try:
                    await installations.rotate_installation(
                        session, row, resolved.credentials, client=client
                    )
                    return 200
                except HTTPException as exc:
                    await session.rollback()
                    return exc.status_code

        assert sorted(await asyncio.wait_for(asyncio.gather(rotate(), rotate()), 5)) == [200, 409]


async def test_rotation_cancels_claimed_work_and_invalidates_old_binding(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, resolved = await seed_account(db)
    job = MessagingJob(
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=0,
        recipient_address=link.address,
        provider="telegram",
        event_key="out:1",
        direction="outbound",
        text="private",
        status="ready_to_send",
        next_attempt_at=now(),
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()
    assert claim is not None
    row = await db.get(MessagingInstallation, resolved.installation_id)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: identity_response())
    ) as client:
        await installations.rotate_installation(db, row, resolved.credentials, client=client)
    assert await worker._authorize_send(*claim) is None
    await db.refresh(job)
    assert job.status == "cancelled" and job.claim_token is None and job.lease_expires_at is None


async def test_disabled_owner_cannot_authorize_send(messaging_db, monkeypatch):

    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = MessagingJob(
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=0,
        recipient_address=link.address,
        provider="telegram",
        event_key="out:1",
        direction="outbound",
        text="private",
        status="ready_to_send",
        next_attempt_at=now(),
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()
    owner = await db.get(User, link.user_id)
    owner.is_active = False
    await db.commit()
    assert await worker._authorize_send(*claim) is None


async def test_whatsapp_version_is_not_part_of_identity(messaging_db):
    db, _ = messaging_db
    _, resolved = await seed_account(db, provider="whatsapp")
    row = await db.get(MessagingInstallation, resolved.installation_id)
    credentials = replace(resolved.credentials, whatsapp_graph_version="v25.0")
    response = httpx.Response(
        200,
        headers={"facebook-api-version": "v25.0"},
        json={"id": "100001", "display_phone_number": "+32 470 000 001"},
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as client:
        await installations.rotate_installation(db, row, credentials, client=client)
    assert row.account_scope == "100001" and row.remote_account_hint == "+32470000001"
    assert (await db.scalar(select(MessagingInstallation.generation))) == 2


async def test_whatsapp_version_mismatch_cannot_rotate_installation(messaging_db):
    db, _ = messaging_db
    _, resolved = await seed_account(db, provider="whatsapp")
    row = await db.get(MessagingInstallation, resolved.installation_id)
    before = row.encrypted_credentials
    credentials = replace(resolved.credentials, whatsapp_graph_version="v21.0")
    response = httpx.Response(
        200,
        headers={"facebook-api-version": "v25.0"},
        json={"id": "100001", "display_phone_number": "+32 470 000 001"},
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as client:
        with pytest.raises(HTTPException) as error:
            await installations.rotate_installation(db, row, credentials, client=client)
    assert error.value.status_code == 422
    await db.refresh(row)
    assert row.encrypted_credentials == before and row.generation == 1


async def test_authorized_send_keeps_original_recipient_and_releases_locks(
    messaging_db, monkeypatch
):
    db, sessions = messaging_db
    link, resolved = await seed_account(db)
    job = await service.queue_outbound(
        db,
        user_id=link.user_id,
        provider="telegram",
        text="approved text",
        request_id=str(uuid4()),
        binding_id=f"{link.id}:{link.binding_epoch}",
    )
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()
    original_address = link.address

    async def deliver(_client, address, text, credentials):
        assert address == original_address and text == "approved text"
        assert credentials == resolved.credentials
        # Revocation can take all the same locks while HTTP is in flight.
        async with sessions() as other:
            await asyncio.wait_for(service.revoke(other, link.user_id, "telegram"), 2)
            current = await other.get(MessagingLink, link.id)
            current.address = "32479999999"
            await other.commit()
        return DeliveryResult("provider-message", now())

    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=deliver))
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "record_send_result", AsyncMock())
    async with httpx.AsyncClient() as client:
        await worker.send(client, *claim)
    await db.refresh(job)
    assert job.status == "accepted" and job.recipient_address == original_address


async def test_expired_or_rebound_claim_cannot_send(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await service.queue_outbound(
        db,
        user_id=link.user_id,
        provider="telegram",
        text="approved text",
        request_id=str(uuid4()),
        binding_id=f"{link.id}:{link.binding_epoch}",
    )
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()
    await db.refresh(job)
    job.lease_expires_at = now() - timedelta(seconds=1)
    link.binding_epoch += 1
    link.address = "32479999999"
    await db.commit()
    assert await worker._authorize_send(*claim) is None
    await db.refresh(job)
    assert job.status == "ready_to_send" and job.claim_token == claim[1]
    async with sessions() as recovery:
        await worker._recover_expired(recovery)
    await db.refresh(job)
    assert job.status == "ready_to_send" and job.claim_token is None
    replacement = await worker.claim()
    assert replacement is not None
    assert await worker.generate(*replacement) is False
    await db.refresh(job)
    assert job.status == "failed" and job.error == "channel_unavailable"
