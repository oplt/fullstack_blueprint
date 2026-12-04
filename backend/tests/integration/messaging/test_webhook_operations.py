"""P1-04: webhook operation fencing, reconciliation and owner-specific health."""

import asyncio
from types import SimpleNamespace

import pytest
from backend.core.config import settings
from backend.modules.messaging import installations, service, webhooks
from backend.modules.messaging.models import MessagingInstallation
from backend.tests.factories.messaging import seed_account
from fastapi import HTTPException

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


class Setup:
    def __init__(self, *, url: str, started: asyncio.Event, release: asyncio.Event):
        self.url = url
        self.started = started
        self.release = release

    async def configure(self, _http, _credentials, _identifier):
        self.started.set()
        await self.release.wait()
        return True, None

    async def inspect(self, _http, _credentials):
        return {"result": {"url": self.url}}


def setup_adapter(monkeypatch, setup):
    monkeypatch.setattr(webhooks, "get_adapter", lambda _provider: SimpleNamespace(setup=setup))


async def test_rotation_during_configure_requires_reconciliation(messaging_db, monkeypatch):
    db, sessions = messaging_db
    monkeypatch.setattr(settings, "MESSAGING_PUBLIC_BASE_URL", "https://api.example.com")
    link, _ = await seed_account(db)
    row = await db.get(MessagingInstallation, link.installation_id)
    started = asyncio.Event()
    release = asyncio.Event()
    setup_adapter(
        monkeypatch, Setup(url=webhooks.callback_url(row), started=started, release=release)
    )
    task = asyncio.create_task(webhooks.provision(db, row, configure=True, client=object()))
    await asyncio.wait_for(started.wait(), 3)
    try:
        async with sessions() as rotation:
            current = await rotation.get(MessagingInstallation, row.id)
            current.generation += 1
            current.webhook_status = "unconfigured"
            current.last_webhook_at = None
            current.webhook_observed_generation = None
            await rotation.commit()
    finally:
        release.set()

    with pytest.raises(HTTPException) as changed:
        await asyncio.wait_for(task, 3)
    assert changed.value.status_code == 409
    fresh = await db.get(MessagingInstallation, row.id, populate_existing=True)
    assert fresh.webhook_status == "unconfigured"
    assert fresh.operation_status == "needs_reconciliation"
    assert fresh.operation_error == "generation_changed"


async def test_revocation_during_configure_requires_reconciliation(messaging_db, monkeypatch):
    db, sessions = messaging_db
    monkeypatch.setattr(settings, "MESSAGING_PUBLIC_BASE_URL", "https://api.example.com")
    link, _ = await seed_account(db)
    row = await db.get(MessagingInstallation, link.installation_id)
    started = asyncio.Event()
    release = asyncio.Event()
    setup_adapter(
        monkeypatch, Setup(url=webhooks.callback_url(row), started=started, release=release)
    )
    task = asyncio.create_task(webhooks.provision(db, row, configure=True, client=object()))
    await asyncio.wait_for(started.wait(), 3)
    try:
        async with sessions() as revoker:
            current = await revoker.get(MessagingInstallation, row.id)
            current.status = "revoking"
            current.generation += 1
            await revoker.commit()
    finally:
        release.set()

    with pytest.raises(HTTPException) as changed:
        await asyncio.wait_for(task, 3)
    assert changed.value.status_code == 409
    fresh = await db.get(MessagingInstallation, row.id, populate_existing=True)
    assert fresh.operation_status == "needs_reconciliation"
    assert fresh.operation_error == "installation_revoked"


async def test_concurrent_webhook_operations_are_serialized(messaging_db, monkeypatch):
    db, sessions = messaging_db
    monkeypatch.setattr(settings, "MESSAGING_PUBLIC_BASE_URL", "https://api.example.com")
    link, _ = await seed_account(db)
    row = await db.get(MessagingInstallation, link.installation_id)
    started = asyncio.Event()
    release = asyncio.Event()
    setup_adapter(
        monkeypatch, Setup(url=webhooks.callback_url(row), started=started, release=release)
    )
    first = asyncio.create_task(webhooks.provision(db, row, configure=True, client=object()))
    await asyncio.wait_for(started.wait(), 3)
    try:
        async with sessions() as second_session:
            second = await second_session.get(MessagingInstallation, row.id)
            with pytest.raises(HTTPException) as busy:
                await webhooks.provision(second_session, second, configure=True, client=object())
            assert busy.value.status_code == 409
    finally:
        release.set()
    await asyncio.wait_for(first, 3)


async def test_stuck_revocation_can_be_finalized_without_credentials(messaging_db):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    row = await db.get(MessagingInstallation, link.installation_id)
    row.status = "revoking"
    row.encrypted_credentials = None
    row.generation += 1
    await db.commit()

    await installations.finalize_revocation(db, row, actor_user_id=None)

    fresh = await db.get(MessagingInstallation, row.id, populate_existing=True)
    assert fresh.status == "revoked"
    assert fresh.webhook_status == "operator_removal_required"


async def test_old_observation_is_stale_after_generation_change(messaging_db):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    row = await db.get(MessagingInstallation, link.installation_id)
    row.generation += 1
    row.webhook_observed_generation = row.generation - 1
    row.webhook_status = "configured"
    await db.commit()

    channels = await service.list_channels(db, link.user_id)
    channel = next(item for item in channels if item.provider == "telegram")

    assert channel.installation_webhook_stale is True
    assert channel.installation_webhook_status == "configured"


async def test_unrelated_installation_health_does_not_mark_linked_channel_broken(messaging_db):
    db, _ = messaging_db
    link, _ = await seed_account(db)
    other_link, _ = await seed_account(db, "2")
    other = await db.get(MessagingInstallation, other_link.installation_id)
    other.health_status = "unhealthy"
    other.webhook_status = "mismatch"
    await db.commit()

    channels = await service.list_channels(db, link.user_id)
    channel = next(item for item in channels if item.provider == "telegram")

    assert channel.installation_id == link.installation_id
    assert channel.installation_health != "unhealthy"
    assert channel.installation_webhook_status != "mismatch"
    assert channel.installation_webhook_stale is False
