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

from .models import MessagingInstallation, MessagingLink, now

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


async def installation_policy(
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
    return resolve_policy()


async def messaging_authorization(
    db: AsyncSession,
    link: MessagingLink,
    user_id: str,
) -> MessagingAuthorization:
    installation = (
        await db.get(MessagingInstallation, link.installation_id) if link.installation_id else None
    )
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
    return MessagingAuthorization(
        bridge_scope=installation.scope,
        owner_user_id=link.user_id,
        tenant_id=installation.organization_id or installation.tenant_id or "deployment",
        organization_id=installation.organization_id,
        project_id=installation.project_id,
        policy=policy,
        version=installation.generation,
    )


def job_policy(authorization: MessagingAuthorization, snapshot: str | None) -> ProcessingPolicy:
    """Never let a later policy change relax the policy captured at admission."""
    return strictest(authorization.policy, parse_policy(snapshot))
