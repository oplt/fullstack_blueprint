"""P1-05: multi-phone WhatsApp routing and receipt evidence edge cases."""

import hashlib
import hmac
import json
from datetime import timedelta

import httpx
import pytest
from backend.core.db.dependencies import get_db
from backend.modules.messaging import service
from backend.modules.messaging.models import MessagingJob, MessagingReceipt, now
from backend.modules.messaging.providers import NormalizedBatch, Receipt
from backend.modules.messaging.router import router
from backend.tests.factories.messaging import seed_account
from fastapi import FastAPI
from sqlalchemy import func, select

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


def whatsapp_payload(phone_ids, *, key="wamid.1", timestamp=None, recipient=None):
    stamp = timestamp or str(int(now().timestamp()))
    entries = []
    for phone_id in phone_ids:
        status = {
            "id": key,
            "status": "delivered",
            "timestamp": stamp,
        }
        if recipient is not None:
            status["recipient_id"] = recipient
        entries.append(
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": phone_id},
                            "statuses": [status],
                        },
                    }
                ]
            }
        )
    return {"object": "whatsapp_business_account", "entry": entries}


def signed(raw: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


async def test_generic_callback_ignores_unknown_phone_under_valid_app(messaging_db):
    db, _ = messaging_db
    _link, bot = await seed_account(db, provider="whatsapp")
    payload = whatsapp_payload([bot.scope, "999999999999999"])
    raw = json.dumps(payload).encode()
    app = FastAPI()
    app.include_router(router)

    async def database():
        yield db

    app.dependency_overrides[get_db] = database
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="https://test"
    ) as client:
        response = await client.post(
            "/webhooks/whatsapp",
            content=raw,
            headers={"X-Hub-Signature-256": signed(raw, bot.credentials.whatsapp_app_secret)},
        )

    assert response.status_code == 200
    assert response.json()["ignored"] == 1
    assert await db.scalar(select(func.count()).select_from(MessagingReceipt)) == 1


async def test_wrong_app_signature_rejects_every_partition(messaging_db):
    db, _ = messaging_db
    _link, bot = await seed_account(db, provider="whatsapp")
    raw = json.dumps(whatsapp_payload([bot.scope])).encode()
    app = FastAPI()
    app.include_router(router)

    async def database():
        yield db

    app.dependency_overrides[get_db] = database
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="https://test"
    ) as client:
        response = await client.post(
            "/webhooks/whatsapp",
            content=raw,
            headers={"X-Hub-Signature-256": signed(raw, "wrong-app-secret")},
        )

    assert response.status_code == 403
    assert await db.scalar(select(func.count()).select_from(MessagingReceipt)) == 0


async def test_invalid_receipt_time_does_not_block_later_same_status(messaging_db):
    db, _ = messaging_db
    _link, bot = await seed_account(db, provider="whatsapp")
    invalid = Receipt(
        "whatsapp",
        "wamid.invalid",
        "delivered",
        now() - timedelta(days=30),
    )

    await service.ingest_events(db, bot, NormalizedBatch(receipts=[invalid]))
    assert await db.scalar(select(func.count()).select_from(MessagingReceipt)) == 0

    valid = Receipt("whatsapp", "wamid.invalid", "delivered", now())
    await service.ingest_events(db, bot, NormalizedBatch(receipts=[valid]))

    assert await db.scalar(select(func.count()).select_from(MessagingReceipt)) == 1


async def test_read_before_delivered_keeps_earliest_delivery_evidence(messaging_db):
    db, _ = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    job = MessagingJob(
        id="receipt-job",
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=link.binding_epoch,
        recipient_address=link.address,
        provider="whatsapp",
        event_key="out:receipt",
        direction="outbound",
        text="hello",
        status="accepted",
        delivery_status="accepted",
        provider_message_id="wamid.1",
        next_attempt_at=now(),
    )
    db.add(job)
    await db.commit()
    read_at = now()
    delivered_at = read_at - timedelta(seconds=10)

    await service.ingest_events(
        db,
        bot,
        NormalizedBatch(receipts=[Receipt("whatsapp", "wamid.1", "read", read_at)]),
    )
    await service.ingest_events(
        db,
        bot,
        NormalizedBatch(receipts=[Receipt("whatsapp", "wamid.1", "delivered", delivered_at)]),
    )

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.delivery_status == "read"
    assert fresh.delivered_at == delivered_at
    assert fresh.read_at == read_at


async def test_receipt_recipient_mismatch_is_not_applied(messaging_db):
    db, _ = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    job = MessagingJob(
        id="recipient-job",
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=link.binding_epoch,
        recipient_address=link.address,
        provider="whatsapp",
        event_key="out:recipient",
        direction="outbound",
        text="hello",
        status="accepted",
        delivery_status="accepted",
        provider_message_id="wamid.2",
        next_attempt_at=now(),
    )
    db.add(job)
    await db.commit()

    await service.ingest_events(
        db,
        bot,
        NormalizedBatch(
            receipts=[
                Receipt(
                    "whatsapp",
                    "wamid.2",
                    "delivered",
                    now(),
                    recipient="32479999999",
                )
            ]
        ),
    )

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.delivery_status == "accepted"
    assert fresh.error == "receipt_recipient_mismatch"
