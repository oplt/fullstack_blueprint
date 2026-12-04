"""P0-06: organization policy and explicit access scope are enforced end to end."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.modules.identity.models import User
from backend.modules.identity.organizations.models import Organization, OrganizationMember
from backend.modules.messaging import installations, service, worker
from backend.modules.messaging.installations import (
    ResolvedInstallation,
    _credentials_payload,
    credential_cipher,
)
from backend.modules.messaging.models import MessagingInstallation, MessagingJob, MessagingLink, now
from backend.modules.messaging.providers import Incoming, NormalizedBatch, ProviderCredentials
from backend.tests.factories.messaging import seed_account
from fastapi import HTTPException
from sqlalchemy import func, select

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def seed_org_account(db, suffix="1", policy="cloud_allowed"):
    credentials = ProviderCredentials(
        telegram_token=f"5000{suffix}:" + "x" * 32,
        telegram_webhook_secret=f"org-secret-{suffix}",
    )
    user = User(
        id=f"org-user-{suffix}",
        email=f"org-{suffix}@example.test",
        password_hash="x",  # noqa: S106
    )
    organization = Organization(
        id=f"org-{suffix}",
        owner_id=user.id,
        name=f"Org {suffix}",
        slug=f"org-{suffix}",
        processing_policy=policy,
    )
    installation = MessagingInstallation(
        id=f"org-installation-{suffix}",
        provider="telegram",
        owner_user_id=user.id,
        tenant_id=organization.id,
        organization_id=organization.id,
        scope="organization",
        account_scope=f"5000{suffix}",
        generation=1,
        status="active",
        encrypted_credentials=credential_cipher().encrypt(_credentials_payload(credentials)),
    )
    link = MessagingLink(
        id=f"org-link-{suffix}",
        user_id=user.id,
        provider="telegram",
        installation_id=installation.id,
        installation_scope=installation.account_scope,
        address=f"3247000{suffix}",
        status="active",
        generation=installation.generation,
        binding_epoch=0,
        last_inbound_at=now(),
    )
    db.add_all(
        [
            user,
            organization,
            OrganizationMember(organization_id=organization.id, user_id=user.id, role="owner"),
            installation,
            link,
        ]
    )
    await db.commit()
    resolved = ResolvedInstallation(
        "telegram", installation, credentials, credentials.telegram_webhook_secret, ""
    )
    return user, organization, installation, link, resolved


async def test_org_installation_requires_membership_and_org_administration(
    messaging_db, monkeypatch
):
    db, _ = messaging_db
    owner = User(id="org-owner", email="org-owner@example.test", password_hash="x")  # noqa: S106
    outsider = User(id="outside", email="outside@example.test", password_hash="x")  # noqa: S106
    organization = Organization(id="org", owner_id=owner.id, name="Org", slug="org")
    db.add_all(
        [
            owner,
            outsider,
            organization,
            OrganizationMember(organization_id=organization.id, user_id=owner.id, role="owner"),
        ]
    )
    await db.commit()
    organization_id = organization.id
    monkeypatch.setattr(
        installations, "verify_identity", AsyncMock(return_value=("50000", "verified"))
    )
    credentials = ProviderCredentials(
        telegram_token="50000:" + "x" * 32,
        telegram_webhook_secret="org-secret",  # noqa: S106 - test secret
    )

    with pytest.raises(HTTPException) as denied:
        await installations.create_installation(
            db,
            provider="telegram",
            credentials=credentials,
            label="org bridge",
            owner_user_id=outsider.id,
            scope="organization",
            organization_id=organization_id,
        )
    assert denied.value.status_code == 403

    row = await installations.create_installation(
        db,
        provider="telegram",
        credentials=credentials,
        label="org bridge",
        owner_user_id=owner.id,
        scope="organization",
        organization_id=organization_id,
    )
    assert row.scope == "organization" and row.organization_id == organization_id
    assert row.tenant_id == organization_id


async def test_org_installation_is_visible_only_to_members(messaging_db):
    db, _ = messaging_db
    member, _organization, installation, _link, _ = await seed_org_account(db)
    outsider = User(id="outsider", email="outside@example.test", password_hash="x")  # noqa: S106
    deployment_link, _ = await seed_account(db, "deployment")
    db.add(outsider)
    await db.commit()

    member_rows = await installations.active_installations(db, "telegram", user_id=member.id)
    outsider_rows = await installations.active_installations(db, "telegram", user_id=outsider.id)

    assert installation.id in {row.id for row in member_rows}
    assert installation.id not in {row.id for row in outsider_rows}
    # Existing deployment installations remain available and deployment-scoped.
    assert deployment_link.installation_id in {row.id for row in outsider_rows}
    deployment = await db.get(MessagingInstallation, deployment_link.installation_id)
    assert deployment.scope == "deployment"


async def test_local_only_org_blocks_external_outbound_at_admission(messaging_db):
    db, _ = messaging_db
    user, _organization, _installation, link, _ = await seed_org_account(db, policy="local_only")

    with pytest.raises(HTTPException) as denied:
        await service.queue_outbound(
            db,
            user_id=user.id,
            provider="telegram",
            text="hello",
            request_id=str(uuid4()),
            binding_id=f"{link.id}:{link.binding_epoch}",
        )

    assert denied.value.status_code == 403
    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 0


async def test_local_only_org_ignores_new_inbound_without_job(messaging_db):
    db, _ = messaging_db
    _user, _organization, _installation, link, resolved = await seed_org_account(
        db, policy="local_only"
    )

    result = await service.ingest_events(
        db,
        resolved,
        NormalizedBatch(events=[Incoming("telegram", link.address, "local-1", "hello", now())]),
    )

    assert result.ignored == 1 and result.accepted == 0
    assert await db.scalar(select(func.count()).select_from(MessagingJob)) == 0


async def test_org_job_persists_immutable_authorization_snapshot(messaging_db):
    db, _ = messaging_db
    user, organization, installation, link, _ = await seed_org_account(db)

    job = await service.queue_outbound(
        db,
        user_id=user.id,
        provider="telegram",
        text="hello",
        request_id=str(uuid4()),
        binding_id=f"{link.id}:{link.binding_epoch}",
    )

    assert job.owner_user_id == user.id
    assert job.tenant_id == organization.id
    assert job.organization_id == organization.id
    assert job.project_id is None
    assert job.processing_policy == "cloud_allowed"
    assert job.authorization_scope == "organization"
    assert job.scope_version == installation.generation


async def test_membership_removal_after_enqueue_blocks_egress(messaging_db, monkeypatch):
    db, sessions = messaging_db
    user, _organization, _installation, link, _ = await seed_org_account(db)
    job = await service.queue_outbound(
        db,
        user_id=user.id,
        provider="telegram",
        text="hello",
        request_id=str(uuid4()),
        binding_id=f"{link.id}:{link.binding_epoch}",
    )
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    provider = AsyncMock()
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))
    async with sessions() as revoker:
        await revoker.execute(
            OrganizationMember.__table__.delete().where(
                OrganizationMember.organization_id == _organization.id,
                OrganizationMember.user_id == user.id,
            )
        )
        await revoker.commit()

    await worker.send(object(), *claim)

    provider.assert_not_awaited()
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed" and fresh.error == "organization_access_denied"


async def test_policy_tightening_after_enqueue_blocks_egress_even_with_local_ai(
    messaging_db, monkeypatch
):
    db, sessions = messaging_db
    user, organization, _installation, link, _ = await seed_org_account(db)
    job = await service.queue_outbound(
        db,
        user_id=user.id,
        provider="telegram",
        text="hello",
        request_id=str(uuid4()),
        binding_id=f"{link.id}:{link.binding_epoch}",
    )
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    provider = AsyncMock()
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))
    organization.processing_policy = "local_only"
    await db.commit()

    await worker.send(object(), *claim)

    provider.assert_not_awaited()
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed" and fresh.error == "processing_policy_blocked"


async def test_org_member_cannot_read_another_owners_conversation(messaging_db):
    db, _ = messaging_db
    first, organization, _installation, link, _ = await seed_org_account(db)
    second = User(
        id="org-user-member",
        email="org-member@example.test",
        password_hash="x",  # noqa: S106
    )
    db.add_all(
        [
            second,
            OrganizationMember(organization_id=organization.id, user_id=second.id, role="member"),
        ]
    )
    await db.commit()
    await service.queue_outbound(
        db,
        user_id=first.id,
        provider="telegram",
        text="private",
        request_id=str(uuid4()),
        binding_id=f"{link.id}:{link.binding_epoch}",
    )

    page = await service.list_messages(db, second.id)

    assert page.items == []
