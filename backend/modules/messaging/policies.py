"""Messaging eligibility and external delivery policy shared by pairing and queueing."""

import hashlib
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.processing_policy import ProcessingPolicy, allows_cloud_text, resolve_policy
from backend.modules.identity.models import User
from backend.modules.integrations.service import IntegrationRegistry

from .models import MessagingLink, now

ACTIVE_LINK_STATUS = "active"
PAIR_TOKEN_LENGTH = 32
WHATSAPP_PROVIDER_WINDOW = timedelta(hours=24)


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


def external_delivery_allowed() -> bool:
    policy = resolve_policy()
    if policy is ProcessingPolicy.LOCAL_ONLY:
        return False
    return allows_cloud_text(policy)


def ensure_external_delivery_allowed() -> None:
    if not settings.MESSAGING_ENABLED:
        raise HTTPException(503, "Messaging is disabled")
    if not external_delivery_allowed():
        raise HTTPException(
            403,
            "External messaging delivery is blocked by the active processing policy",
        )
