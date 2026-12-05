"""Browser-confirmed pairing with installation-generation-bound phone proofs."""

import secrets
from datetime import timedelta
from typing import cast

from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.identity.models import User

from .installations import (
    ResolvedInstallation,
    active_installations,
    credential_scope,
    legacy_account_conflict,
    legacy_credentials_eligible,
)
from .models import MessagingInstallation, MessagingLink, MessagingPair, now, uid
from .policies import (
    ACTIVE_LINK_STATUS,
    PAIR_TOKEN_LENGTH,
    MessagingAccessDenied,
    _audit,
    digest,
    eligible,
    ensure_external_delivery_allowed,
    installation_policy,
)
from .providers import Incoming, Provider, configured


async def create_pair(  # noqa: C901, PLR0912
    db: AsyncSession, user_id: str, provider: Provider, installation_id: str | None = None
):
    if not settings.MESSAGING_ENABLED or (
        provider == "whatsapp" and not settings.MESSAGING_WHATSAPP_ENABLED
    ):
        raise HTTPException(503, "Channel unavailable")
    if not configured(provider) and not await active_installations(db, provider, user_id=user_id):
        raise HTTPException(503, "Channel unavailable")
    ensure_external_delivery_allowed()
    # Serialize pairing creation/revocation for the same owner.
    user = await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not eligible(user):
        raise HTTPException(403, "Account unavailable")
    existing = await db.scalar(
        select(MessagingLink.id).where(
            MessagingLink.user_id == user_id,
            MessagingLink.provider == provider,
            MessagingLink.status == ACTIVE_LINK_STATUS,
        )
    )
    if existing:
        raise HTTPException(409, "Disconnect the existing channel first")
    installations = await active_installations(db, provider, user_id=user_id)
    installation = next((row for row in installations if row.id == installation_id), None)
    if installation_id and installation is None:
        raise HTTPException(404, "Provider installation unavailable")
    if not installation_id and installations:
        if len(installations) != 1:
            raise HTTPException(422, "Select a provider installation")
        installation = installations[0]
    if installation is not None:
        try:
            policy = await installation_policy(db, installation, user_id)
        except MessagingAccessDenied as exc:
            raise HTTPException(403, exc.code) from None
        ensure_external_delivery_allowed(policy)
    if installation is None:
        credentials = await legacy_credentials_eligible(db, provider)
        if credentials is None:
            raise HTTPException(
                409,
                "Legacy provider account is unavailable or claimed by an explicit installation",
            )
        installation_scope = credential_scope(provider, credentials)
        destination = (
            credentials.telegram_bot_username
            if provider == "telegram"
            else credentials.whatsapp_display_number
        )
    else:
        installation_scope = installation.account_scope
        destination = installation.remote_account_hint
    if not destination:
        raise HTTPException(503, "Channel destination not configured")
    await db.execute(
        delete(MessagingPair).where(
            MessagingPair.user_id == user_id, MessagingPair.provider == provider
        )
    )
    token = secrets.token_urlsafe(24)
    expires = now() + timedelta(seconds=settings.MESSAGING_PAIR_TTL_SECONDS)
    pair = MessagingPair(
        digest=digest(token),
        user_id=user_id,
        provider=provider,
        installation_id=installation.id if installation else None,
        installation_scope=installation_scope,
        status="pending",
        installation_generation=installation.generation
        if installation
        else settings.MESSAGING_LEGACY_GENERATION,
        expires_at=expires,
    )
    db.add(pair)
    await _audit(db, user_id, "messaging.pair_requested", {"provider": provider})
    await db.commit()
    return token, expires, pair.digest, destination


async def get_pair(db: AsyncSession, user_id: str, pair_id: str) -> MessagingPair:
    pair = await db.scalar(
        select(MessagingPair)
        .where(MessagingPair.digest == pair_id, MessagingPair.user_id == user_id)
        .with_for_update()
    )
    if pair is None:
        raise HTTPException(404, "Pairing request not found")
    return pair


async def pair_status(db: AsyncSession, user_id: str, pair_id: str) -> MessagingPair:
    pair = await get_pair(db, user_id, pair_id)
    if pair.status in {"pending", "pending_confirmation"} and pair.expires_at <= now():
        pair.status = "expired"
        await db.commit()
    return pair


async def cancel_pair(db: AsyncSession, user_id: str, pair_id: str) -> None:
    pair = await get_pair(db, user_id, pair_id)
    if pair.status in {"consumed", "cancelled", "expired"}:
        return
    pair.status = "cancelled"
    pair.consumed_at = now()
    await _audit(db, user_id, "messaging.pair_cancelled", {"provider": pair.provider})
    await db.commit()


async def _restore_link(db: AsyncSession, pair: MessagingPair, link: MessagingLink) -> bool:
    inactive = await db.scalar(
        select(MessagingLink)
        .where(
            MessagingLink.user_id == pair.user_id,
            MessagingLink.provider == pair.provider,
            MessagingLink.status != ACTIVE_LINK_STATUS,
        )
        .with_for_update()
    )
    if inactive is not None:
        link.id = inactive.id
        link.binding_epoch = inactive.binding_epoch + 1
        try:
            async with db.begin_nested():
                await db.execute(
                    update(MessagingLink)
                    .where(MessagingLink.id == inactive.id)
                    .values(
                        address=link.address,
                        installation_id=link.installation_id,
                        installation_scope=link.installation_scope,
                        status=ACTIVE_LINK_STATUS,
                        generation=link.generation,
                        binding_epoch=link.binding_epoch,
                        last_inbound_at=link.last_inbound_at,
                    )
                )
        except IntegrityError as exc:
            constraint = getattr(exc.orig, "constraint_name", None) or getattr(
                getattr(exc.orig, "__cause__", None), "constraint_name", None
            )
            if constraint not in {
                "uq_messaging_provider_address_active",
                "uq_messaging_provider_address",
                "uq_messaging_user_provider",
            }:
                raise
            raise HTTPException(409, "This provider account is already linked") from None
        return True
    return False


async def _confirmed_link(db: AsyncSession, user_id: str, pair: MessagingPair) -> MessagingLink:
    existing = await db.scalar(
        select(MessagingLink).where(
            MessagingLink.user_id == user_id,
            MessagingLink.provider == pair.provider,
            MessagingLink.address == pair.remote_address,
            MessagingLink.status == ACTIVE_LINK_STATUS,
            MessagingLink.installation_id == pair.installation_id,
        )
    )
    if existing is not None:
        return existing
    raise HTTPException(409, "Pairing request was already used")


async def confirm_pair(  # noqa: C901
    db: AsyncSession, user_id: str, pair_id: str
) -> MessagingLink:
    ensure_external_delivery_allowed()
    user = await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not eligible(user):
        raise HTTPException(403, "Account unavailable")
    # Global order: owner -> installation -> pair/link -> job.
    installation_id = await db.scalar(
        select(MessagingPair.installation_id).where(
            MessagingPair.digest == pair_id, MessagingPair.user_id == user_id
        )
    )
    installation = None
    if installation_id:
        installation = await db.scalar(
            select(MessagingInstallation)
            .where(MessagingInstallation.id == installation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    if installation is not None:
        try:
            policy = await installation_policy(db, installation, user_id)
        except MessagingAccessDenied as exc:
            raise HTTPException(403, exc.code) from None
        ensure_external_delivery_allowed(policy)
    pair = await db.scalar(
        select(MessagingPair)
        .where(MessagingPair.digest == pair_id, MessagingPair.user_id == user_id)
        .with_for_update()
    )
    if pair is None:
        raise HTTPException(404, "Pairing request not found")
    _require_provider(pair.provider)
    if pair.status == "consumed":
        return await _confirmed_link(db, user_id, pair)
    if pair.status != "pending_confirmation":
        raise HTTPException(409, "Pairing request is not ready for confirmation")
    if pair.expires_at <= now():
        pair.status = "expired"
        await db.commit()
        raise HTTPException(410, "Pairing request expired")
    if not pair.remote_address or not pair.provider_event_at:
        raise HTTPException(403, "Account is not eligible for pairing")
    generation, installation_scope = await _confirmed_installation(db, pair, installation)
    created = now()
    link = MessagingLink(
        id=uid(),
        user_id=user_id,
        installation_id=pair.installation_id,
        installation_scope=installation_scope,
        provider=pair.provider,
        address=pair.remote_address,
        status=ACTIVE_LINK_STATUS,
        generation=generation,
        binding_epoch=0,
        created_at=created,
        last_inbound_at=pair.provider_event_at,
    )
    if await _restore_link(db, pair, link):
        pair.status = "consumed"
        pair.consumed_at = now()
        await _audit(db, user_id, "messaging.pair_confirmed", {"provider": pair.provider})
        await db.commit()
        return link
    try:
        async with db.begin_nested():
            await db.execute(
                insert(MessagingLink).values(
                    id=link.id,
                    user_id=link.user_id,
                    installation_id=link.installation_id,
                    installation_scope=link.installation_scope,
                    provider=link.provider,
                    address=link.address,
                    status=link.status,
                    generation=link.generation,
                    binding_epoch=link.binding_epoch,
                    created_at=link.created_at,
                    last_inbound_at=link.last_inbound_at,
                )
            )
    except IntegrityError:
        pair.status = "consumed"
        pair.consumed_at = now()
        await db.commit()
        raise HTTPException(409, "This provider account is already linked") from None
    pair.status = "consumed"
    pair.consumed_at = now()
    await _audit(db, user_id, "messaging.pair_confirmed", {"provider": pair.provider})
    await db.commit()
    return link


async def _confirmed_installation(
    db: AsyncSession, pair: MessagingPair, installation
) -> tuple[int, str]:
    if not pair.installation_id:
        credentials = await legacy_credentials_eligible(db, cast(Provider, pair.provider))
        if credentials is None:
            if await legacy_account_conflict(db, cast(Provider, pair.provider)):
                raise HTTPException(409, "Provider account changed")
            # No legacy credentials are configured. Preserve an already-proven
            # pair only at the current operator generation; the resulting link
            # cannot send until legacy credentials are configured again.
            if pair.installation_generation != settings.MESSAGING_LEGACY_GENERATION:
                raise HTTPException(409, "Provider account changed")
            return pair.installation_generation, pair.installation_scope or "legacy"
        scope = credential_scope(pair.provider, credentials) or "legacy"
        if (
            pair.installation_scope != scope
            or pair.installation_generation != settings.MESSAGING_LEGACY_GENERATION
        ):
            raise HTTPException(409, "Provider account changed")
        return settings.MESSAGING_LEGACY_GENERATION, scope
    if (
        installation is None
        or installation.status not in {"active", "degraded"}
        or installation.generation != pair.installation_generation
        or installation.account_scope != pair.installation_scope
    ):
        raise HTTPException(409, "Provider installation is no longer available")
    return installation.generation, installation.account_scope


def _require_provider(provider: str) -> None:
    if provider == "whatsapp" and not settings.MESSAGING_WHATSAPP_ENABLED:
        raise HTTPException(503, "Channel unavailable")


async def _accept_pair(
    db: AsyncSession, resolved: ResolvedInstallation, event: Incoming, token: str
) -> None:
    if len(token) != PAIR_TOKEN_LENGTH:
        raise ValueError("invalid pairing token")
    key = digest(token)
    owner = await db.scalar(
        select(MessagingPair.user_id).where(
            MessagingPair.digest == key, MessagingPair.provider == event.provider
        )
    )
    if not owner:
        raise ValueError("unknown pairing token")
    await db.execute(
        select(User)
        .where(User.id == owner)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if resolved.installation_id:
        current = await db.scalar(
            select(MessagingInstallation)
            .where(MessagingInstallation.id == resolved.installation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            current is None
            or current.status not in {"active", "degraded"}
            or current.generation != resolved.generation
        ):
            raise ValueError("stale installation")
    pair = await db.scalar(
        select(MessagingPair)
        .where(MessagingPair.digest == key, MessagingPair.provider == event.provider)
        .with_for_update()
    )
    if pair is None or pair.installation_id != resolved.installation_id:
        raise ValueError("unknown pairing token")
    user = await db.get(User, owner)
    _validate_pair_proof(user, pair, resolved, event)
    if pair.status == "pending_confirmation":
        if pair.remote_address != event.address:
            raise ValueError("pairing conflict")
        return
    if pair.status != "pending":
        raise ValueError("unusable pairing token")
    pair.status = "pending_confirmation"
    pair.remote_address = event.address
    pair.remote_name = event.remote_name
    pair.proof_received_at = now()
    pair.provider_event_at = min(event.timestamp, now())


def _validate_pair_proof(user, pair, resolved: ResolvedInstallation, event: Incoming) -> None:
    if pair.installation_scope != resolved.scope:
        raise ValueError("pairing account changed")
    if (
        not eligible(user)
        or pair.expires_at <= now()
        or event.timestamp < pair.created_at - timedelta(seconds=5)
        or resolved.generation != pair.installation_generation
    ):
        raise ValueError("expired pairing token")


async def current_pair(db: AsyncSession, user_id: str, provider: Provider) -> MessagingPair | None:
    pair_id = await db.scalar(
        select(MessagingPair.digest).where(
            MessagingPair.user_id == user_id,
            MessagingPair.provider == provider,
            MessagingPair.status.in_(("pending", "pending_confirmation")),
        )
    )
    return await pair_status(db, user_id, pair_id) if pair_id else None
