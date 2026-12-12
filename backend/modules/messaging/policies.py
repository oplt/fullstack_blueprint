"""Messaging eligibility and external delivery policy shared by pairing and queueing."""

import hashlib
from dataclasses import dataclass
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.processing_policy import (
    ProcessingPolicy,
    allows_cloud_text,
    parse_policy,
    resolve_policy,
    strictest,
)
from backend.modules.identity.models import User
from backend.modules.identity.organizations.policy import resolve_for_organization
from backend.modules.identity.organizations.repository import OrganizationsRepository
from backend.modules.integrations.service import IntegrationRegistry
from backend.modules.projects.permissions import SqlAlchemyProjectAccessPort

from .models import MessagingInstallation, MessagingJob, MessagingLink, now

ACTIVE_LINK_STATUS = "active"
PAIR_TOKEN_LENGTH = 32
WHATSAPP_PROVIDER_WINDOW = timedelta(hours=24)


class MessagingAccessDenied(Exception):
    """The current user may not use this installation or its capabilities."""

    def __init__(self, code: str = "organization_access_denied") -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class MessagingAuthorization:
    bridge_scope: str
    owner_user_id: str | None
    tenant_id: str
    organization_id: str | None
    project_id: str | None
    policy: ProcessingPolicy
    version: int


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def _audit(db: AsyncSession, user_id: str | None, action: str, metadata: dict) -> None:
    await IntegrationRegistry(db).audit(user_id or "deployment", None, user_id, action, metadata)


def eligible(user: User | None) -> bool:
    return bool(
        user and user.is_active and (user.is_verified or not settings.REQUIRE_EMAIL_VERIFICATION)
    )


def window_open(link: MessagingLink) -> bool:
    if link.provider != "whatsapp":
        return True
    grace = timedelta(minutes=settings.MESSAGING_WHATSAPP_SESSION_GRACE_MINUTES)
    window = min(
        timedelta(hours=settings.MESSAGING_WHATSAPP_SESSION_HOURS), WHATSAPP_PROVIDER_WINDOW
    )
    return now() - link.last_inbound_at < window - grace


def external_delivery_allowed(policy: ProcessingPolicy | None = None) -> bool:
    effective = policy or resolve_policy()
    if effective is ProcessingPolicy.LOCAL_ONLY:
        return False
    return allows_cloud_text(effective)


def ensure_external_delivery_allowed(policy: ProcessingPolicy | None = None) -> None:
    if not settings.MESSAGING_ENABLED:
        raise HTTPException(503, "Messaging is disabled")
    if not external_delivery_allowed(policy):
        raise HTTPException(
            403,
            "External messaging delivery is blocked by the active processing policy",
        )


async def installation_policy(  # noqa: C901 - explicit scope/policy matrix
    db: AsyncSession,
    installation: MessagingInstallation,
    user_id: str,
) -> ProcessingPolicy:
    """Authorize a user against an explicit installation and return its policy.

    Deployment-scoped installations preserve the legacy behavior. Personal
    installations are owner-only. Organization installations require current
    membership; deployment administrator status alone is not sufficient.
    """
    if installation.status not in {"active", "degraded"}:
        raise MessagingAccessDenied("installation_unavailable")
    if not installation.allow_text:
        raise MessagingAccessDenied("capability_disabled")
    if installation.scope == "personal":
        if installation.owner_user_id != user_id:
            raise MessagingAccessDenied("personal_installation_denied")
        if installation.project_id:
            allowed = await SqlAlchemyProjectAccessPort(db).has_project_access(
                installation.project_id, user_id
            )
            if not allowed:
                raise MessagingAccessDenied("project_access_denied")
        return resolve_policy()
    if installation.scope == "organization":
        if not installation.organization_id:
            raise MessagingAccessDenied("organization_scope_missing")
        membership = await OrganizationsRepository(db).get_membership(
            installation.organization_id, user_id
        )
        if membership is None:
            raise MessagingAccessDenied("organization_access_denied")
        return await resolve_for_organization(db, installation.organization_id)
    if installation.scope == "deployment":
        return resolve_policy()
    raise MessagingAccessDenied("unknown_installation_scope")


async def messaging_authorization(
    db: AsyncSession,
    link: MessagingLink,
    user_id: str,
) -> MessagingAuthorization:
    if link.installation_id is not None:
        installation = await db.get(MessagingInstallation, link.installation_id)
        if installation is None:
            # An explicit link whose installation disappeared is not a legacy
            # alias. Fail closed instead of falling back to deployment policy.
            raise MessagingAccessDenied("installation_unavailable")
    else:
        installation = None
    if installation is None:
        # Environment singleton: deployment-scoped compatibility behavior.
        return MessagingAuthorization(
            bridge_scope="deployment",
            owner_user_id=link.user_id,
            tenant_id="deployment",
            organization_id=None,
            project_id=None,
            policy=resolve_policy(),
            version=0,
        )
    policy = await installation_policy(db, installation, user_id)
    if installation.scope == "organization":
        tenant_id = installation.organization_id
    elif installation.scope == "personal":
        # Canonical personal tenant convention used by assistant/AI runs.
        tenant_id = user_id
    else:
        tenant_id = installation.tenant_id or "deployment"
    return MessagingAuthorization(
        bridge_scope=installation.scope,
        owner_user_id=link.user_id,
        tenant_id=tenant_id or "deployment",
        organization_id=installation.organization_id,
        project_id=installation.project_id,
        policy=policy,
        version=installation.generation,
    )


def assert_job_scope(job: MessagingJob, authorization: MessagingAuthorization) -> None:
    """Fence a job to the immutable authorization snapshot written at admission.

    Older deployment jobs without an owner snapshot keep conservative legacy
    compatibility only while they remain deployment-scoped. Any organization or
    personal context, or any populated snapshot, must match exactly.
    """
    if (
        job.owner_user_id is None
        and job.organization_id is None
        and job.project_id is None
        and job.authorization_scope in {None, "deployment"}
        and authorization.bridge_scope == "deployment"
    ):
        return
    expected = (
        authorization.owner_user_id,
        authorization.tenant_id,
        authorization.organization_id,
        authorization.project_id,
        authorization.bridge_scope,
        authorization.version,
    )
    actual = (
        job.owner_user_id,
        job.tenant_id,
        job.organization_id,
        job.project_id,
        job.authorization_scope,
        job.scope_version,
    )
    if actual != expected:
        raise MessagingAccessDenied("authorization_scope_changed")


def job_policy(authorization: MessagingAuthorization, snapshot: str | None) -> ProcessingPolicy:
    """Never let a later policy change relax the policy captured at admission."""
    return strictest(authorization.policy, parse_policy(snapshot))
