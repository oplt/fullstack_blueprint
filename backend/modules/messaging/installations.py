"""Messaging provider installations and encrypted credential resolution.

The deployment-wide singleton configured through environment variables remains
supported as a read-only compatibility mode. Explicit installations are stored
encrypted and can be rotated or revoked without touching user phone links.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.integrations.service import IntegrationRegistry, IntegrationSecretCipher

from .models import (
    MessagingInstallation,
    MessagingJob,
    MessagingLink,
    MessagingPair,
    now,
    uid,
)
from .providers import (
    Provider,
    ProviderCredentials,
    credentials_configured,
    digest_secret,
    discover_telegram_identity,
    env_credentials,
    equals,
    probe,
)

MIN_CREDENTIAL_KEY_LENGTH = 32
DEPLOYMENT_TENANT = "deployment"
INSTALLATION_STATUSES = frozenset({"active", "degraded", "revoked"})


@dataclass(frozen=True, slots=True)
class ResolvedInstallation:
    provider: Provider
    installation: MessagingInstallation | None
    credentials: ProviderCredentials
    webhook_secret: str
    verify_token: str

    @property
    def installation_id(self) -> str | None:
        return self.installation.id if self.installation else None

    @property
    def generation(self) -> int:
        return self.installation.generation if self.installation else 0

    @property
    def phone_id(self) -> str:
        return self.credentials.whatsapp_phone_id


def credential_cipher() -> IntegrationSecretCipher:
    key = settings.MESSAGING_CREDENTIAL_KEY.get_secret_value()
    if len(key) < MIN_CREDENTIAL_KEY_LENGTH:
        if settings.is_production:
            raise HTTPException(503, "Messaging credential encryption is not configured")
        # Development compatibility only; production refuses this fallback.
        key = settings.JWT_SECRET
    return IntegrationSecretCipher(key)


def _credentials_payload(credentials: ProviderCredentials) -> dict[str, str]:
    return {
        "telegram_token": credentials.telegram_token,
        "telegram_webhook_secret": credentials.telegram_webhook_secret,
        "telegram_bot_username": credentials.telegram_bot_username,
        "whatsapp_token": credentials.whatsapp_token,
        "whatsapp_phone_id": credentials.whatsapp_phone_id,
        "whatsapp_app_secret": credentials.whatsapp_app_secret,
        "whatsapp_verify_token": credentials.whatsapp_verify_token,
        "whatsapp_graph_version": credentials.whatsapp_graph_version,
        "whatsapp_display_number": credentials.whatsapp_display_number,
    }


def _credentials_from_payload(payload: dict[str, str]) -> ProviderCredentials:
    return ProviderCredentials(
        telegram_token=str(payload.get("telegram_token") or ""),
        telegram_webhook_secret=str(payload.get("telegram_webhook_secret") or ""),
        telegram_bot_username=str(payload.get("telegram_bot_username") or ""),
        whatsapp_token=str(payload.get("whatsapp_token") or ""),
        whatsapp_phone_id=str(payload.get("whatsapp_phone_id") or ""),
        whatsapp_app_secret=str(payload.get("whatsapp_app_secret") or ""),
        whatsapp_verify_token=str(payload.get("whatsapp_verify_token") or ""),
        whatsapp_graph_version=str(payload.get("whatsapp_graph_version") or "v21.0"),
        whatsapp_display_number=str(payload.get("whatsapp_display_number") or ""),
    )


def installation_credentials(installation: MessagingInstallation) -> ProviderCredentials:
    if not installation.encrypted_credentials:
        return env_credentials(installation.provider)  # type: ignore[arg-type]
    payload = credential_cipher().decrypt(installation.encrypted_credentials)
    return _credentials_from_payload(payload)


def secrets_equal(digest: str | None, candidate: str) -> bool:
    return bool(digest) and equals(digest_secret(candidate), digest)


def installation_view_hint(installation: MessagingInstallation) -> str | None:
    return installation.remote_account_hint


async def list_installations(db: AsyncSession, *, provider: Provider | None = None):
    statement = select(MessagingInstallation).order_by(MessagingInstallation.created_at)
    if provider:
        statement = statement.where(MessagingInstallation.provider == provider)
    return list((await db.scalars(statement)).all())


async def active_installations(db: AsyncSession, provider: Provider) -> list[MessagingInstallation]:
    rows = (
        await db.scalars(
            select(MessagingInstallation)
            .where(
                MessagingInstallation.provider == provider,
                MessagingInstallation.status.in_(("active", "degraded")),
            )
            .order_by(MessagingInstallation.created_at)
        )
    ).all()
    return list(rows)


async def resolve_installation(  # noqa: C901, PLR0911, PLR0912, PLR0913
    db: AsyncSession,
    provider: Provider,
    *,
    installation_id: str | None = None,
    webhook_secret: str = "",
    verify_token: str = "",
    raw: bytes | None = None,
    signature: str = "",
    phone_ids: set[str] | None = None,
) -> ResolvedInstallation | None:
    """Resolve and authenticate a webhook against an active installation.

    Existing environment-managed deployments are returned as a synthetic
    singleton when no explicit installation matches.
    """

    if installation_id:
        row = await db.scalar(
            select(MessagingInstallation).where(
                MessagingInstallation.id == installation_id,
                MessagingInstallation.provider == provider,
                MessagingInstallation.status.in_(("active", "degraded")),
            )
        )
        if row is None:
            return None
        credentials = installation_credentials(row)
        if provider == "telegram":
            if not secrets_equal(row.webhook_secret_digest, webhook_secret):
                return None
        elif raw is not None:
            if phone_ids is not None and credentials.whatsapp_phone_id not in phone_ids:
                return None
            if not _signature_matches(raw, signature, credentials):
                return None
        elif not secrets_equal(row.webhook_secret_digest, verify_token):
            return None
        return ResolvedInstallation(provider, row, credentials, webhook_secret, verify_token)

    rows = await active_installations(db, provider)
    for row in rows:
        credentials = installation_credentials(row)
        if provider == "telegram":
            if secrets_equal(row.webhook_secret_digest, webhook_secret):
                return ResolvedInstallation(
                    provider, row, credentials, webhook_secret, verify_token
                )
        elif raw is not None:
            if phone_ids is not None and credentials.whatsapp_phone_id not in phone_ids:
                continue
            if _signature_matches(raw, signature, credentials):
                return ResolvedInstallation(
                    provider, row, credentials, webhook_secret, verify_token
                )
        elif secrets_equal(row.webhook_secret_digest, verify_token):
            return ResolvedInstallation(provider, row, credentials, webhook_secret, verify_token)
    # Environment singleton compatibility.
    credentials = env_credentials(provider)
    if not credentials_configured(provider, credentials):
        return None
    if provider == "telegram":
        if not equals(webhook_secret, credentials.telegram_webhook_secret):
            return None
    elif raw is not None:
        if phone_ids is not None and credentials.whatsapp_phone_id not in phone_ids:
            return None
        if not _signature_matches(raw, signature, credentials):
            return None
    elif not equals(verify_token, credentials.whatsapp_verify_token):
        return None
    return ResolvedInstallation(
        provider,
        None,
        credentials,
        credentials.telegram_webhook_secret,
        credentials.whatsapp_verify_token,
    )


def _signature_matches(raw: bytes, signature: str, credentials: ProviderCredentials) -> bool:
    from .providers import verify_whatsapp  # noqa: PLC0415 - avoid call cycle in tests

    return verify_whatsapp(raw, signature, credentials.whatsapp_app_secret)


async def installation_credentials_by_link(
    db: AsyncSession, link: MessagingLink
) -> ProviderCredentials | None:
    if link.installation_id:
        row = await db.scalar(
            select(MessagingInstallation).where(
                MessagingInstallation.id == link.installation_id,
                MessagingInstallation.status.in_(("active", "degraded")),
            )
        )
        if row is None:
            return None
        if row.generation != link.generation:
            return None
        return installation_credentials(row)
    credentials = env_credentials(link.provider)  # type: ignore[arg-type]
    return credentials if credentials_configured(link.provider, credentials) else None  # type: ignore[arg-type]


def _audit(db: AsyncSession):
    return IntegrationRegistry(db, credential_cipher())


async def create_installation(  # noqa: PLR0913
    db: AsyncSession,
    *,
    provider: Provider,
    credentials: ProviderCredentials,
    label: str,
    owner_user_id: str,
    tenant_id: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> MessagingInstallation:
    if not credentials_configured(provider, credentials):
        raise HTTPException(422, "Provider credentials are incomplete or invalid")
    remote_id: str | None = None
    remote_hint: str | None = None
    if provider == "telegram":
        async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=3)) as owned:
            http = client or owned
            remote_id, username, error = await discover_telegram_identity(http, credentials)
        if error or not remote_id:
            raise HTTPException(502, "Telegram bot token could not be verified")
        remote_hint = f"@{username}" if username else remote_id
    else:
        graph = credentials.whatsapp_graph_version
        if not credentials.whatsapp_phone_id.isdigit():
            raise HTTPException(422, "WhatsApp phone number id is invalid")
        async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=3)) as owned:
            healthy = await probe(client or owned, provider, credentials)
        if not healthy:
            raise HTTPException(502, "WhatsApp credentials could not be verified")
        remote_id = f"{credentials.whatsapp_phone_id}:{graph}"
        remote_hint = credentials.whatsapp_display_number or credentials.whatsapp_phone_id[-4:]
    existing = await db.scalar(
        select(MessagingInstallation).where(
            MessagingInstallation.provider == provider,
            MessagingInstallation.remote_account_id == remote_id,
            MessagingInstallation.status != "revoked",
        )
    )
    if existing:
        raise HTTPException(409, "This provider account is already installed")
    webhook_secret = (
        credentials.telegram_webhook_secret
        if provider == "telegram"
        else credentials.whatsapp_verify_token
    )
    row = MessagingInstallation(
        id=uid(),
        provider=provider,
        owner_user_id=owner_user_id,
        tenant_id=tenant_id or DEPLOYMENT_TENANT,
        label=label.strip()[:120],
        status="active",
        generation=1,
        encrypted_credentials=credential_cipher().encrypt(_credentials_payload(credentials)),
        remote_account_id=remote_id,
        remote_account_hint=remote_hint,
        webhook_secret_digest=digest_secret(webhook_secret),
        last_checked_at=now(),
    )
    db.add(row)
    await db.flush()
    await _audit(db).audit(
        row.tenant_id or DEPLOYMENT_TENANT,
        None,
        owner_user_id,
        "messaging.installation_created",
        {"provider": provider, "installation_id": row.id},
    )
    await db.commit()
    return row


async def test_installation(
    db: AsyncSession,
    installation: MessagingInstallation,
    *,
    client: httpx.AsyncClient | None = None,
) -> bool:
    credentials = installation_credentials(installation)
    async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=3)) as owned:
        healthy = await probe(client or owned, installation.provider, credentials)  # type: ignore[arg-type]
    installation.health_status = "healthy" if healthy else "unhealthy"  # type: ignore[attr-defined]
    installation.last_checked_at = now()
    installation.error_code = None if healthy else "health_check_failed"
    await _audit(db).audit(
        installation.tenant_id or DEPLOYMENT_TENANT,
        None,
        installation.owner_user_id,
        "messaging.installation_tested",
        {"healthy": healthy, "installation_id": installation.id},
    )
    await db.commit()
    return healthy


async def rotate_installation(
    db: AsyncSession, installation: MessagingInstallation, credentials: ProviderCredentials
) -> None:
    if installation.provider not in {"telegram", "whatsapp"}:
        raise HTTPException(422, "Unsupported provider")
    if not credentials_configured(installation.provider, credentials):  # type: ignore[arg-type]
        raise HTTPException(422, "Provider credentials are incomplete or invalid")
    installation.encrypted_credentials = credential_cipher().encrypt(
        _credentials_payload(credentials)
    )
    installation.generation += 1
    installation.status = "active"
    installation.updated_at = datetime.now(UTC)
    installation.error_code = None
    secret = (
        credentials.telegram_webhook_secret
        if installation.provider == "telegram"
        else credentials.whatsapp_verify_token
    )
    installation.webhook_secret_digest = digest_secret(secret)
    await db.execute(
        MessagingLink.__table__.update()
        .where(MessagingLink.installation_id == installation.id)
        .values(status="requires_repair", generation=installation.generation)
    )
    await db.execute(
        MessagingJob.__table__.update()
        .where(
            MessagingJob.installation_id == installation.id,
            MessagingJob.status.in_(("pending", "generating", "ready_to_send")),
        )
        .values(status="cancelled", error="credentials_rotated", completed_at=now())
    )
    await _audit(db).audit(
        installation.tenant_id or DEPLOYMENT_TENANT,
        None,
        installation.owner_user_id,
        "messaging.installation_rotated",
        {"installation_id": installation.id},
    )
    await db.commit()


async def revoke_installation(
    db: AsyncSession, installation: MessagingInstallation, *, actor_user_id: str | None
) -> None:
    installation.status = "revoked"
    installation.revoked_at = now()
    installation.encrypted_credentials = None
    installation.generation += 1
    installation.webhook_secret_digest = None
    await db.execute(
        MessagingLink.__table__.update()
        .where(MessagingLink.installation_id == installation.id)
        .values(status="revoked")
    )
    await db.execute(
        MessagingPair.__table__.delete().where(MessagingPair.installation_id == installation.id)
    )
    await db.execute(
        MessagingJob.__table__.update()
        .where(
            MessagingJob.installation_id == installation.id,
            MessagingJob.status.in_(("pending", "generating", "ready_to_send")),
        )
        .values(status="cancelled", error="installation_revoked", completed_at=now())
    )
    await _audit(db).audit(
        installation.tenant_id or DEPLOYMENT_TENANT,
        None,
        actor_user_id,
        "messaging.installation_revoked",
        {"installation_id": installation.id},
    )
    await db.commit()
