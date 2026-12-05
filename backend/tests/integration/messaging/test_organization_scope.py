"""P0-06: organization policy and explicit access scope are enforced end to end."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.modules.identity.models import User
from backend.modules.identity.organizations.models import Organization, OrganizationMember
from backend.modules.messaging import installations, policies, service, worker
from backend.modules.messaging import router as messaging_router
from backend.modules.messaging.installations import (
    ResolvedInstallation,
    _credentials_payload,
    credential_cipher,
)
from backend.modules.messaging.models import MessagingInstallation, MessagingJob, MessagingLink, now
from backend.modules.messaging.providers import Incoming, NormalizedBatch, ProviderCredentials
from backend.modules.projects.models import Project, ProjectMember
from backend.tests.factories.messaging import seed_account
from fastapi import HTTPException
from sqlalchemy import func, select, update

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


async def test_local_only_org_channel_reports_policy_blocked(messaging_db):
    db, _ = messaging_db
    user, _organization, _installation, _link, _ = await seed_org_account(db, policy="local_only")

    channels = await service.list_channels(db, user.id)
    telegram = next(channel for channel in channels if channel.provider == "telegram")

    assert telegram.linked is True
    assert telegram.configured is True
    assert telegram.delivery_allowed is False
    assert telegram.link_status == "active"


async def test_membership_removal_requires_relink_and_hides_org_history(messaging_db):
    db, _ = messaging_db
    user, organization, _installation, link, _ = await seed_org_account(db)
    # An accessible deployment installation must not make the inaccessible
    # organization link look configured.
    await seed_account(db, "deployment")
    job = await service.queue_outbound(
        db,
        user_id=user.id,
        provider="telegram",
        text="private",
        request_id=str(uuid4()),
        binding_id=f"{link.id}:{link.binding_epoch}",
    )
    await db.execute(
        OrganizationMember.__table__.delete().where(
            OrganizationMember.organization_id == organization.id,
            OrganizationMember.user_id == user.id,
        )
    )
    await db.commit()

    channels = await service.list_channels(db, user.id)
    telegram = next(channel for channel in channels if channel.provider == "telegram")
    assert telegram.linked is True
    assert telegram.configured is False
    assert telegram.delivery_allowed is False
    assert telegram.link_status == "requires_repair"

    page = await service.list_messages(db, user.id)
    assert page.items == []
    # History is retained, not erased.
    assert await db.get(MessagingJob, job.id) is not None


async def test_health_scopes_installations_and_queue_to_the_owner(messaging_db, monkeypatch):
    db, _ = messaging_db
    first_link, _ = await seed_account(db, "1")
    second_user, _organization, _installation, second_link, _ = await seed_org_account(db, "2")
    first_job = await service.queue_outbound(
        db,
        user_id=first_link.user_id,
        provider="telegram",
        text="first",
        request_id=str(uuid4()),
        binding_id=f"{first_link.id}:{first_link.binding_epoch}",
    )
    second_job = await service.queue_outbound(
        db,
        user_id=second_user.id,
        provider="telegram",
        text="second",
        request_id=str(uuid4()),
        binding_id=f"{second_link.id}:{second_link.binding_epoch}",
    )
    second_job.created_at = now() - timedelta(hours=1)
    await db.commit()
    monkeypatch.setattr(messaging_router, "_worker_healthy", AsyncMock(return_value=True))

    health = await messaging_router.messaging_health(
        db, SimpleNamespace(id=first_link.user_id, is_admin=False)
    )
    admin_health = await messaging_router.messaging_health(
        db, SimpleNamespace(id=first_link.user_id, is_admin=True)
    )

    # Only the owner's accessible deployment installation is counted; the other
    # owner's organization installation is not.
    assert health.installations == 1
    assert admin_health.installations == 1
    # The older foreign job must not leak into this owner's queue age.
    assert health.oldest_queue_seconds < 60
    assert admin_health.oldest_queue_seconds < 60
    assert first_job.status in {"ready_to_send", "pending", "sending"}


async def test_personal_installation_rejects_unowned_project(messaging_db, monkeypatch):
    db, sessions = messaging_db
    owner = User(id="project-owner", email="project-owner@example.test", password_hash="x")  # noqa: S106
    outsider = User(id="project-outsider", email="outside@example.test", password_hash="x")  # noqa: S106
    project = Project(id="owned-project", owner_id=owner.id, name="Owned")
    owner_id = owner.id
    outsider_id = outsider.id
    project_id = project.id
    db.add_all(
        [
            owner,
            outsider,
            project,
            ProjectMember(project_id=project_id, user_id=owner_id, role="owner"),
        ]
    )
    await db.commit()
    monkeypatch.setattr(
        installations, "verify_identity", AsyncMock(return_value=("50001", "verified"))
    )
    credentials = ProviderCredentials(
        telegram_token="50001:" + "x" * 32,
        telegram_webhook_secret="project-secret",  # noqa: S106 - test secret
    )

    with pytest.raises(HTTPException) as denied:
        await installations.create_installation(
            db,
            provider="telegram",
            credentials=credentials,
            label="personal",
            owner_user_id=outsider_id,
            scope="personal",
            project_id=project_id,
        )
    assert denied.value.status_code == 403

    await installations.create_installation(
        db,
        provider="telegram",
        credentials=credentials,
        label="personal",
        owner_user_id=owner_id,
        scope="personal",
        project_id=project_id,
    )
    async with sessions() as check:
        row = await check.scalar(
            select(MessagingInstallation).where(MessagingInstallation.account_scope == "50001")
        )
        assert row is not None
        assert row.tenant_id == owner_id
        assert row.project_id == project_id


async def test_missing_explicit_installation_and_unknown_scope_fail_closed(messaging_db):
    db, _ = messaging_db
    missing = MessagingLink(
        id="missing-install-link",
        user_id="owner",
        provider="telegram",
        address="32470000001",
        installation_id="does-not-exist",
        installation_scope="missing",
        status="active",
        generation=1,
        binding_epoch=0,
        last_inbound_at=now(),
    )
    with pytest.raises(service.MessagingAccessDenied) as unavailable:
        await service.messaging_authorization(db, missing, "owner")
    assert unavailable.value.code == "installation_unavailable"

    user, _organization, _installation, _link, _ = await seed_org_account(db)
    with pytest.raises(service.MessagingAccessDenied) as unknown:
        await policies.installation_policy(
            db,
            SimpleNamespace(scope="mystery", status="active", allow_text=True),
            user.id,
        )
    assert unknown.value.code == "unknown_installation_scope"


async def test_immutable_scope_mismatch_blocks_send(messaging_db, monkeypatch):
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
    provider = AsyncMock()
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))
    await db.execute(
        update(MessagingJob).where(MessagingJob.id == job.id).values(tenant_id="tampered-tenant")
    )
    await db.commit()

    await worker.send(object(), *claim)

    provider.assert_not_awaited()
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed"
    assert fresh.error == "authorization_scope_changed"


async def test_disabled_user_before_send_fails_closed(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await service.queue_outbound(
        db,
        user_id=link.user_id,
        provider="telegram",
        text="hello",
        request_id=str(uuid4()),
        binding_id=f"{link.id}:{link.binding_epoch}",
    )
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()
    provider = AsyncMock()
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))
    async with sessions() as disabler:
        current = await disabler.get(User, link.user_id)
        current.is_active = False
        await disabler.commit()

    await worker.send(object(), *claim)

    provider.assert_not_awaited()
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed"
    assert fresh.error == "channel_unavailable"


async def test_membership_removal_before_generation_fails_pending_job(messaging_db, monkeypatch):
    db, sessions = messaging_db
    user, organization, installation, link, _ = await seed_org_account(db)
    job = MessagingJob(
        id="org-pending",
        link_id=link.id,
        installation_id=installation.id,
        installation_scope=installation.account_scope,
        installation_generation=installation.generation,
        binding_epoch=link.binding_epoch,
        recipient_address=link.address,
        owner_user_id=user.id,
        tenant_id=organization.id,
        organization_id=organization.id,
        processing_policy="cloud_allowed",
        authorization_scope="organization",
        scope_version=installation.generation,
        provider="telegram",
        event_key="org-pending",
        direction="inbound",
        text="/ask hello",
        status="pending",
        next_attempt_at=now(),
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claim = await worker.claim()
    async with sessions() as remover:
        await remover.execute(
            OrganizationMember.__table__.delete().where(
                OrganizationMember.organization_id == organization.id,
                OrganizationMember.user_id == user.id,
            )
        )
        await remover.commit()

    assert await worker.generate(*claim) is False

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed"
    assert fresh.error == "organization_access_denied"
