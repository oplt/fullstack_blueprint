"""P1-05: multi-phone WhatsApp routing and receipt evidence edge cases."""

import hashlib
import hmac
import json
from datetime import timedelta

import backend.modules.messaging.router as messaging_router_module
import httpx
import pytest
from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.modules.identity.models import User
from backend.modules.messaging import installations, service
from backend.modules.messaging.installations import _credentials_payload, credential_cipher
from backend.modules.messaging.models import (
    MessagingInstallation,
    MessagingJob,
    MessagingLink,
    MessagingReceipt,
    now,
)
from backend.modules.messaging.providers import (
    NormalizedBatch,
    ProviderCredentials,
    Receipt,
    normalize_whatsapp_batch,
)
from backend.modules.messaging.router import router
from backend.tests.factories.messaging import seed_account
from fastapi import FastAPI
from sqlalchemy import func, select

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

ENV_PHONE_ID = "100000000000099"
ENV_APP_SECRET = "env-app-secret-1234567890"  # noqa: S105 - test fixture
ENV_VERIFY_TOKEN = "env-verify-token-123"  # noqa: S105 - test fixture


def legacy_credentials(*, phone_id=ENV_PHONE_ID, app_secret=ENV_APP_SECRET):
    return ProviderCredentials(
        whatsapp_token="env-token",  # noqa: S106 - test fixture
        whatsapp_phone_id=phone_id,
        whatsapp_app_secret=app_secret,
        whatsapp_verify_token=ENV_VERIFY_TOKEN,
        whatsapp_graph_version="v25.0",
    )


def configure_env(monkeypatch, credentials):
    monkeypatch.setattr(settings, "MESSAGING_WHATSAPP_TOKEN", credentials.whatsapp_token)
    monkeypatch.setattr(settings, "MESSAGING_WHATSAPP_PHONE_ID", credentials.whatsapp_phone_id)
    monkeypatch.setattr(settings, "MESSAGING_WHATSAPP_APP_SECRET", credentials.whatsapp_app_secret)
    monkeypatch.setattr(
        settings, "MESSAGING_WHATSAPP_VERIFY_TOKEN", credentials.whatsapp_verify_token
    )
    monkeypatch.setattr(
        settings, "MESSAGING_WHATSAPP_GRAPH_VERSION", credentials.whatsapp_graph_version
    )


def whatsapp_message_payload(phone_id, address, *, key="wamid.legacy", timestamp=None):
    stamp = timestamp or str(int(now().timestamp()))
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": phone_id},
                            "messages": [
                                {
                                    "from": address,
                                    "id": key,
                                    "type": "text",
                                    "text": {"body": "hello"},
                                    "timestamp": stamp,
                                }
                            ],
                        },
                    }
                ]
            }
        ],
    }


async def seed_legacy_link(db, phone_id, *, address="32470000009"):
    user = User(
        id="legacy-user",
        email="legacy@example.test",
        password_hash="disabled",  # noqa: S106 - test fixture
    )
    db.add(user)
    await db.flush()
    link = MessagingLink(
        id="legacy-link",
        user_id=user.id,
        installation_id=None,
        installation_scope=phone_id,
        provider="whatsapp",
        address=address,
        status="active",
        generation=0,
        binding_epoch=0,
        last_inbound_at=now(),
    )
    db.add(link)
    await db.commit()
    return link


def client_for(db):
    app = FastAPI()
    app.include_router(router)

    async def database():
        yield db

    app.dependency_overrides[get_db] = database
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="https://test")


def whatsapp_payload(phone_ids, *, key="wamid.1", timestamp=None, recipient="32470000001"):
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
    link, bot = await seed_account(db, provider="whatsapp")
    invalid = Receipt(
        "whatsapp",
        "wamid.invalid",
        "delivered",
        now() - timedelta(days=30),
        link.address,
    )

    await service.ingest_events(db, bot, NormalizedBatch(receipts=[invalid]))
    assert await db.scalar(select(func.count()).select_from(MessagingReceipt)) == 0

    valid = Receipt("whatsapp", "wamid.invalid", "delivered", now(), link.address)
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
        NormalizedBatch(receipts=[Receipt("whatsapp", "wamid.1", "read", read_at, link.address)]),
    )
    await service.ingest_events(
        db,
        bot,
        NormalizedBatch(
            receipts=[Receipt("whatsapp", "wamid.1", "delivered", delivered_at, link.address)]
        ),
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
    assert fresh.error is None

    # The wrong-recipient evidence is quarantined and cannot suppress a later
    # valid receipt for the same provider message/status.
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
                    recipient=link.address,
                )
            ]
        ),
    )

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.delivery_status == "delivered"
    assert fresh.error is None


async def test_legacy_env_only_challenge_and_generic_post(messaging_db, monkeypatch):
    db, _ = messaging_db
    credentials = legacy_credentials()
    configure_env(monkeypatch, credentials)
    link = await seed_legacy_link(db, credentials.whatsapp_phone_id)
    async with client_for(db) as client:
        challenge = await client.get(
            "/webhooks/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": credentials.whatsapp_verify_token,
                "hub.challenge": "12345",
            },
        )
        assert challenge.status_code == 200
        assert challenge.text == "12345"

        raw = json.dumps(
            whatsapp_message_payload(credentials.whatsapp_phone_id, link.address)
        ).encode()
        response = await client.post(
            "/webhooks/whatsapp",
            content=raw,
            headers={"X-Hub-Signature-256": signed(raw, credentials.whatsapp_app_secret)},
        )

    assert response.status_code == 200
    assert response.json()["accepted"] == 1
    assert (
        await db.scalar(
            select(func.count()).select_from(MessagingJob).where(MessagingJob.link_id == link.id)
        )
        == 1
    )


async def test_mixed_explicit_and_env_same_app_route_distinct_phone_ids(messaging_db, monkeypatch):
    db, _ = messaging_db
    explicit_link, bot = await seed_account(db, provider="whatsapp")
    credentials = legacy_credentials(app_secret=bot.credentials.whatsapp_app_secret)
    configure_env(monkeypatch, credentials)
    legacy_link = await seed_legacy_link(db, credentials.whatsapp_phone_id)
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": phone_id},
                            "messages": [
                                {
                                    "from": address,
                                    "id": f"wamid.{phone_id}",
                                    "type": "text",
                                    "text": {"body": "hello"},
                                    "timestamp": str(int(now().timestamp())),
                                }
                            ],
                        },
                    }
                ]
            }
            for phone_id, address in (
                (bot.scope, explicit_link.address),
                (credentials.whatsapp_phone_id, legacy_link.address),
            )
        ],
    }
    raw = json.dumps(payload).encode()
    async with client_for(db) as client:
        response = await client.post(
            "/webhooks/whatsapp",
            content=raw,
            headers={"X-Hub-Signature-256": signed(raw, bot.credentials.whatsapp_app_secret)},
        )

    assert response.status_code == 200
    assert response.json()["accepted"] == 2
    assert (
        await db.scalar(
            select(func.count())
            .select_from(MessagingJob)
            .where(MessagingJob.link_id.in_([explicit_link.id, legacy_link.id]))
        )
        == 2
    )


async def test_revoked_explicit_scope_blocks_env_alias(messaging_db, monkeypatch):
    db, _ = messaging_db
    _link, bot = await seed_account(db, provider="whatsapp")
    bot.installation.status = "revoked"
    await db.commit()
    credentials = legacy_credentials(
        phone_id=bot.scope, app_secret=bot.credentials.whatsapp_app_secret
    )
    configure_env(monkeypatch, credentials)
    raw = json.dumps(whatsapp_message_payload(bot.scope, "32470000001")).encode()
    async with client_for(db) as client:
        challenge = await client.get(
            "/webhooks/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": credentials.whatsapp_verify_token,
                "hub.challenge": "12345",
            },
        )
        response = await client.post(
            "/webhooks/whatsapp",
            content=raw,
            headers={"X-Hub-Signature-256": signed(raw, credentials.whatsapp_app_secret)},
        )

    assert challenge.status_code == 403
    assert response.status_code == 200
    assert response.json()["ignored"] == 1
    assert response.json()["accepted"] == 0


async def test_authenticated_empty_non_message_event_is_acknowledged(messaging_db):
    db, _ = messaging_db
    _link, bot = await seed_account(db, provider="whatsapp")
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "account_update",
                        "value": {"event": "verification"},
                    }
                ]
            }
        ],
    }
    raw = json.dumps(payload).encode()
    async with client_for(db) as client:
        response = await client.post(
            "/webhooks/whatsapp",
            content=raw,
            headers={"X-Hub-Signature-256": signed(raw, bot.credentials.whatsapp_app_secret)},
        )

    assert response.status_code == 200
    assert response.json() == {
        "accepted": 0,
        "ignored": 0,
        "invalid": 0,
        "duplicates": 0,
        "throttled": 0,
        "receipts": 0,
    }


async def test_receipt_normalizer_requires_provider_id_and_recipient():
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "111"},
                            "statuses": [
                                {"id": None, "status": "delivered", "timestamp": "1700000000"},
                                {"id": 123, "status": "delivered", "timestamp": "1700000000"},
                                {"id": "", "status": "delivered", "timestamp": "1700000000"},
                                {
                                    "id": "wamid.missing-recipient",
                                    "status": "delivered",
                                    "timestamp": "1700000000",
                                },
                                {
                                    "id": "wamid.bad-recipient",
                                    "status": "delivered",
                                    "timestamp": "1700000000",
                                    "recipient_id": "not-a-phone",
                                },
                                {
                                    "id": "wamid.int-recipient",
                                    "status": "delivered",
                                    "timestamp": "1700000000",
                                    "recipient_id": 123,
                                },
                                {
                                    "id": "wamid.bad-status",
                                    "status": 1,
                                    "timestamp": "1700000000",
                                    "recipient_id": "32470000001",
                                },
                                {
                                    "id": "wamid.valid",
                                    "status": "delivered",
                                    "timestamp": "1700000000",
                                    "recipient_id": "32470000001",
                                },
                            ],
                        },
                    }
                ]
            }
        ],
    }

    batch = normalize_whatsapp_batch(payload, "111")

    assert batch.invalid == 7
    assert [receipt.provider_message_id for receipt in batch.receipts] == ["wamid.valid"]


async def test_receipt_before_acceptance_applies_after_job_exists(messaging_db):
    db, _ = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    await service.ingest_events(
        db,
        bot,
        NormalizedBatch(
            receipts=[Receipt("whatsapp", "wamid.before", "delivered", now(), link.address)]
        ),
    )
    stored = await db.scalar(
        select(MessagingReceipt).where(MessagingReceipt.provider_message_id == "wamid.before")
    )
    assert stored.applied_at is None

    job = MessagingJob(
        id="before-job",
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=link.binding_epoch,
        recipient_address=link.address,
        provider="whatsapp",
        event_key="out:before",
        direction="outbound",
        text="hello",
        status="accepted",
        delivery_status="accepted",
        provider_message_id="wamid.before",
        next_attempt_at=now(),
    )
    db.add(job)
    await db.commit()
    await service.reconcile_receipts(db, job)
    await db.commit()

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.delivery_status == "delivered"
    assert fresh.delivered_at is not None


async def test_duplicate_valid_receipts_keep_earliest_evidence(messaging_db):
    db, _ = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    earlier = now() - timedelta(seconds=30)
    later = now()
    for timestamp in (later, earlier):
        await service.ingest_events(
            db,
            bot,
            NormalizedBatch(
                receipts=[
                    Receipt(
                        "whatsapp",
                        "wamid.duplicate",
                        "delivered",
                        timestamp,
                        link.address,
                    )
                ]
            ),
        )

    rows = (
        await db.scalars(
            select(MessagingReceipt).where(
                MessagingReceipt.provider_message_id == "wamid.duplicate"
            )
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].event_at == earlier


async def test_receipt_stale_relative_to_send_time_is_quarantined(messaging_db):
    db, _ = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    accepted_at = now()
    job = MessagingJob(
        id="stale-receipt-job",
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=link.binding_epoch,
        recipient_address=link.address,
        provider="whatsapp",
        event_key="out:stale",
        direction="outbound",
        text="hello",
        status="accepted",
        delivery_status="accepted",
        provider_message_id="wamid.stale",
        provider_accepted_at=accepted_at,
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
                    "wamid.stale",
                    "delivered",
                    accepted_at
                    - timedelta(seconds=settings.MESSAGING_RECEIPT_CLOCK_SKEW_SECONDS + 1),
                    link.address,
                )
            ]
        ),
    )

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.delivery_status == "accepted"
    assert fresh.delivered_at is None
    receipt = await db.scalar(
        select(MessagingReceipt).where(MessagingReceipt.provider_message_id == "wamid.stale")
    )
    assert receipt.applied_at is not None


async def test_receipt_from_unrelated_account_does_not_apply(messaging_db):
    db, _ = messaging_db
    link, _bot = await seed_account(db, provider="whatsapp")
    _other_link, other_bot = await seed_account(db, "2", provider="whatsapp")
    job = MessagingJob(
        id="account-receipt-job",
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=link.binding_epoch,
        recipient_address=link.address,
        provider="whatsapp",
        event_key="out:account",
        direction="outbound",
        text="hello",
        status="accepted",
        delivery_status="accepted",
        provider_message_id="wamid.account",
        next_attempt_at=now(),
    )
    db.add(job)
    await db.commit()

    await service.ingest_events(
        db,
        other_bot,
        NormalizedBatch(
            receipts=[Receipt("whatsapp", "wamid.account", "delivered", now(), link.address)]
        ),
    )

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.delivery_status == "accepted"


async def test_failure_after_delivery_preserves_delivery_and_records_conflict(messaging_db):
    db, _ = messaging_db
    link, bot = await seed_account(db, provider="whatsapp")
    accepted_at = now()
    job = MessagingJob(
        id="conflict-receipt-job",
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=link.binding_epoch,
        recipient_address=link.address,
        provider="whatsapp",
        event_key="out:conflict",
        direction="outbound",
        text="hello",
        status="accepted",
        delivery_status="accepted",
        provider_message_id="wamid.conflict",
        provider_accepted_at=accepted_at,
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
                    "wamid.conflict",
                    "delivered",
                    accepted_at + timedelta(seconds=1),
                    link.address,
                ),
                Receipt(
                    "whatsapp",
                    "wamid.conflict",
                    "failed",
                    accepted_at + timedelta(seconds=2),
                    link.address,
                ),
            ]
        ),
    )

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.delivery_status == "delivered"
    assert fresh.error == "delivery_evidence_conflict"


async def test_known_phone_routing_ignores_installation_cutoff(messaging_db, monkeypatch):
    db, _ = messaging_db
    credentials = []
    for index in range(60):
        phone_id = f"500000000000{index:03d}"
        credential = ProviderCredentials(
            whatsapp_token=f"token-{index}",
            whatsapp_phone_id=phone_id,
            whatsapp_app_secret=f"app-secret-{index:03d}",
            whatsapp_verify_token=f"verify-{index:03d}",
            whatsapp_graph_version="v25.0",
        )
        credentials.append(credential)
        db.add(
            MessagingInstallation(
                id=f"bulk-{index:03d}",
                provider="whatsapp",
                status="active",
                generation=1,
                account_scope=phone_id,
                remote_account_id=phone_id,
                encrypted_credentials=credential_cipher().encrypt(_credentials_payload(credential)),
            )
        )
    await db.commit()
    rows = await installations.active_installations(db, "whatsapp")
    assert len(rows) == 60

    decrypts = 0
    original = messaging_router_module.installation_credentials

    def counted(row):
        nonlocal decrypts
        decrypts += 1
        return original(row)

    monkeypatch.setattr(messaging_router_module, "installation_credentials", counted)
    selected = credentials[-1]
    raw = json.dumps(
        whatsapp_payload(
            [selected.whatsapp_phone_id, "999999999999999"],
            key="wamid.51",
            recipient="32470000001",
        )
    ).encode()
    async with client_for(db) as client:
        response = await client.post(
            "/webhooks/whatsapp",
            content=raw,
            headers={"X-Hub-Signature-256": signed(raw, selected.whatsapp_app_secret)},
        )

    assert response.status_code == 200
    assert response.json()["ignored"] == 1
    assert response.json()["receipts"] == 1
    # Only the candidate phone ID was decrypted; the 59 unrelated rows were not.
    assert decrypts == 1
