"""Messaging provider installations and encrypted credential resolution.

The deployment-wide singleton configured through environment variables remains
supported as a read-only compatibility mode. Explicit installations are stored
encrypted and can be rotated or revoked without touching user phone links.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime

import httpx
from fastapi import HTTPException
from sqlalchemy import and_, delete, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.identity.organizations.models import OrganizationMember
from backend.modules.identity.organizations.repository import OrganizationsRepository
from backend.modules.integrations.service import IntegrationRegistry, IntegrationSecretCipher
from backend.modules.projects.repository import ProjectsRepository

from .adapters import get_adapter
from .http_client import provider_http_client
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
)

MIN_CREDENTIAL_KEY_LENGTH = 32
DEPLOYMENT_TENANT = "deployment"
INSTALLATION_STATUSES = frozenset({"active", "degraded", "revoked"})


def credential_scope(provider: str, credentials: ProviderCredentials) -> str:
    """Stable provider account identity, independent of credential/version changes."""
    return (
        credentials.telegram_token.partition(":")[0]
        if provider == "telegram"
        else credentials.whatsapp_phone_id
    )


@dataclass(frozen=True, slots=True, repr=False)
class ResolvedInstallation:
    provider: Provider
    installation: MessagingInstallation | None
    credentials: ProviderCredentials
    webhook_secret: str
    verify_token: str
    _generation: int = field(init=False)
    _id: str | None = field(init=False)
    _scope: str = field(init=False)

    def __post_init__(self):
        object.__setattr__(
            self,
            "_generation",
            self.installation.generation
            if self.installation
            else settings.MESSAGING_LEGACY_GENERATION,
        )
        object.__setattr__(self, "_id", self.installation.id if self.installation else None)
        object.__setattr__(
            self,
            "_scope",
            self.installation.account_scope
            if self.installation
            else credential_scope(self.provider, self.credentials) or "legacy",
        )

    @property
    def installation_id(self) -> str | None:
        return self._id

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def scope(self) -> str:
        return self._scope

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
    return asdict(credentials)


def _credentials_from_payload(payload: dict[str, str]) -> ProviderCredentials:
    defaults = ProviderCredentials()
    return ProviderCredentials(
        **{
            field.name: str(payload.get(field.name) or getattr(defaults, field.name))
            for field in fields(defaults)
        }
    )


def installation_credentials(installation: MessagingInstallation) -> ProviderCredentials:
    if not installation.encrypted_credentials:
        raise HTTPException(503, "Provider credentials are unavailable")
    payload = credential_cipher().decrypt(installation.encrypted_credentials)
    return _credentials_from_payload(payload)


def secrets_equal(digest: str | None, candidate: str) -> bool:
    return bool(digest) and equals(digest_secret(candidate), digest)


async def list_installations(
    db: AsyncSession, *, provider: Provider | None = None, limit: int = 100, offset: int = 0
):
    statement = (
        select(MessagingInstallation)
        .order_by(MessagingInstallation.created_at, MessagingInstallation.id)
        .offset(offset)
        .limit(limit)
    )
    if provider:
        statement = statement.where(MessagingInstallation.provider == provider)
    return list((await db.scalars(statement)).all())


async def active_installations(
    db: AsyncSession, provider: Provider, *, user_id: str | None = None
) -> list[MessagingInstallation]:
    statement = select(MessagingInstallation).where(
        MessagingInstallation.provider == provider,
        MessagingInstallation.status.in_(("active", "degraded")),
    )
    if user_id is not None:
        membership = (
            select(OrganizationMember.id)
            .where(
                OrganizationMember.organization_id == MessagingInstallation.organization_id,
                OrganizationMember.user_id == user_id,
            )
            .exists()
        )
        statement = statement.where(
            or_(
                MessagingInstallation.scope == "deployment",
                and_(
                    MessagingInstallation.scope == "personal",
                    MessagingInstallation.owner_user_id == user_id,
                ),
                and_(
                    MessagingInstallation.scope == "organization",
                    membership,
                ),
            )
        )
    rows = (
        await db.scalars(
            statement.order_by(MessagingInstallation.created_at, MessagingInstallation.id)
        )
    ).all()
    return list(rows)


async def ensure_installation_manager(
    db: AsyncSession,
    installation: MessagingInstallation,
    actor_user_id: str | None,
) -> None:
    """Organization installations require org management, not deployment admin alone."""
    if actor_user_id is None:
        return
    if installation.scope == "organization":
        membership = await OrganizationsRepository(db).get_membership(
            installation.organization_id or "", actor_user_id
        )
        if membership is None or membership.role not in {"owner", "admin"}:
            raise HTTPException(403, "Organization administrator access required")
    elif installation.scope == "personal" and installation.owner_user_id != actor_user_id:
        raise HTTPException(403, "Installation owner access required")


async def legacy_account_conflict(db: AsyncSession, provider: Provider) -> bool:
    """True when env credentials exist for an explicitly claimed account scope."""
    credentials = env_credentials(provider)
    if not credentials_configured(provider, credentials):
        return False
    scope = credential_scope(provider, credentials)
    return (
        await db.scalar(
            select(MessagingInstallation.id)
            .where(
                MessagingInstallation.provider == provider,
                MessagingInstallation.account_scope == scope,
            )
            .limit(1)
        )
    ) is not None


async def legacy_credentials_eligible(
    db: AsyncSession, provider: Provider
) -> ProviderCredentials | None:
    """Return env credentials only when the legacy account is still unambiguous.

    Any explicit installation, including a revoked one, permanently claims the
    stable provider account scope. A later environment token/secret introduction
    must not revive an alias for that account.
    """
    credentials = env_credentials(provider)
    if not credentials_configured(provider, credentials):
        return None
    if await legacy_account_conflict(db, provider):
        return None
    return credentials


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
        if provider == "telegram" and not secrets_equal(row.webhook_secret_digest, webhook_secret):
            # Do not decrypt credentials for an unauthenticated Telegram request.
            return None
        credentials = installation_credentials(row)
        if raw is not None:
            if phone_ids is not None and phone_ids != {credentials.whatsapp_phone_id}:
                return None
            if not get_adapter(provider).authenticate(raw, signature, credentials):
                return None
        elif provider == "whatsapp" and not secrets_equal(row.webhook_secret_digest, verify_token):
            return None
        return ResolvedInstallation(provider, row, credentials, webhook_secret, verify_token)

    statement = select(MessagingInstallation).where(
        MessagingInstallation.provider == provider,
        MessagingInstallation.status.in_(("active", "degraded")),
    )
    if provider == "telegram":
        statement = statement.where(
            MessagingInstallation.webhook_secret_digest == digest_secret(webhook_secret)
        )
    elif raw is not None:
        statement = statement.where(MessagingInstallation.account_scope.in_(phone_ids or set()))
    else:
        statement = statement.where(
            MessagingInstallation.webhook_secret_digest == digest_secret(verify_token)
        )
    rows = list(await db.scalars(statement.order_by(MessagingInstallation.id).limit(100)))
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
            if get_adapter(provider).authenticate(raw, signature, credentials):
                return ResolvedInstallation(
                    provider, row, credentials, webhook_secret, verify_token
                )
        elif secrets_equal(row.webhook_secret_digest, verify_token):
            return ResolvedInstallation(provider, row, credentials, webhook_secret, verify_token)
    # Environment singleton compatibility. A shared eligibility helper blocks an
    # alias for any explicitly claimed account, including a revoked one.
    credentials = await legacy_credentials_eligible(db, provider)
    if credentials is None:
        return None
    if provider == "telegram":
        if not equals(webhook_secret, credentials.telegram_webhook_secret):
            return None
    elif raw is not None:
        if phone_ids is not None and credentials.whatsapp_phone_id not in phone_ids:
            return None
        if not get_adapter(provider).authenticate(raw, signature, credentials):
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


async def installation_credentials_by_link(
    db: AsyncSession, link: MessagingLink
) -> ProviderCredentials | None:
    if link.installation_id:
        row = await db.get(MessagingInstallation, link.installation_id)
        if (
            row is None
            or row.status not in {"active", "degraded"}
            or row.generation != link.generation
        ):
            return None
        credentials = installation_credentials(row)
    else:
        credentials = await legacy_credentials_eligible(db, link.provider)  # type: ignore[arg-type]
        if (
            credentials is None
            or link.generation != settings.MESSAGING_LEGACY_GENERATION
            or link.installation_scope != credential_scope(link.provider, credentials)
        ):
            return None
    return credentials if credentials_configured(link.provider, credentials) else None  # type: ignore[arg-type]


def _audit(db: AsyncSession):
    return IntegrationRegistry(db)


async def create_installation(  # noqa: C901, PLR0912, PLR0913
    db: AsyncSession,
    *,
    provider: Provider,
    credentials: ProviderCredentials,
    label: str,
    owner_user_id: str,
    tenant_id: str | None = None,
    scope: str = "deployment",
    organization_id: str | None = None,
    project_id: str | None = None,
    allow_text: bool = True,
    client: httpx.AsyncClient | None = None,
) -> MessagingInstallation:
    if scope not in {"deployment", "personal", "organization"}:
        raise HTTPException(422, "Unsupported installation scope")
    if scope == "organization":
        if not organization_id:
            raise HTTPException(422, "Organization installation requires an organization")
        membership = await OrganizationsRepository(db).get_membership(
            organization_id, owner_user_id
        )
        if membership is None or membership.role not in {"owner", "admin"}:
            raise HTTPException(403, "Organization administrator access required")
    elif organization_id:
        raise HTTPException(422, "Only organization installations may carry an organization")
    if project_id and scope != "personal":
        raise HTTPException(422, "Project scope is available only for personal installations")
    if project_id:
        project = await ProjectsRepository(db).get_by_id_for_user(project_id, owner_user_id)
        if project is None:
            raise HTTPException(403, "Project access denied")
    if not credentials_configured(provider, credentials):
        raise HTTPException(422, "Provider credentials are incomplete or invalid")
    await db.rollback()
    remote_id, remote_hint = await verify_identity(provider, credentials, client)
    legacy = env_credentials(provider)
    if credentials_configured(provider, legacy) and credential_scope(provider, legacy) == remote_id:
        raise HTTPException(409, "This provider account is already configured as a legacy account")
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
        {"scope": f"messaging-account:{provider}:{remote_id}"},
    )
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
    if provider == "telegram":
        secret_digest = digest_secret(webhook_secret)
        collision = await db.scalar(
            select(MessagingInstallation.id)
            .where(
                MessagingInstallation.provider == "telegram",
                MessagingInstallation.webhook_secret_digest == secret_digest,
                MessagingInstallation.status != "revoked",
            )
            .limit(1)
        )
        if collision is not None:
            raise HTTPException(409, "Telegram webhook secret is already in use")
    row = MessagingInstallation(
        id=uid(),
        provider=provider,
        owner_user_id=owner_user_id,
        tenant_id=(
            organization_id
            if scope == "organization"
            else owner_user_id
            if scope == "personal"
            else tenant_id or DEPLOYMENT_TENANT
        ),
        organization_id=organization_id,
        project_id=project_id,
        scope=scope,
        allow_text=allow_text,
        label=label.strip()[:120],
        status="active",
        health_status="healthy",
        generation=1,
        account_scope=remote_id,
        encrypted_credentials=credential_cipher().encrypt(_credentials_payload(credentials)),
        remote_account_id=remote_id,
        remote_account_hint=remote_hint,
        webhook_secret_digest=digest_secret(webhook_secret),
        last_checked_at=now(),
    )
    db.add(row)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "This provider account is already installed") from exc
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
    healthy = await get_adapter(installation.provider).probe(
        client or provider_http_client(), credentials
    )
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
    db: AsyncSession,
    installation: MessagingInstallation,
    credentials: ProviderCredentials,
    *,
    actor_user_id: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> None:
    await ensure_installation_manager(db, installation, actor_user_id)
    if installation.provider not in {"telegram", "whatsapp"}:
        raise HTTPException(422, "Unsupported provider")
    if not credentials_configured(installation.provider, credentials):  # type: ignore[arg-type]
        raise HTTPException(422, "Provider credentials are incomplete or invalid")
    installation_id, generation, provider = (
        installation.id,
        installation.generation,
        installation.provider,
    )
    expected_scope = installation.account_scope or installation.remote_account_id
    if installation.status not in {"active", "degraded"}:
        raise HTTPException(409, "Revoked installations must be installed again")
    secret = (
        credentials.telegram_webhook_secret
        if provider == "telegram"
        else credentials.whatsapp_verify_token
    )
    secret_digest = digest_secret(secret)
    if provider == "telegram":
        collision = await db.scalar(
            select(MessagingInstallation.id)
            .where(
                MessagingInstallation.provider == "telegram",
                MessagingInstallation.webhook_secret_digest == secret_digest,
                MessagingInstallation.id != installation_id,
                MessagingInstallation.status != "revoked",
            )
            .limit(1)
        )
        if collision is not None:
            raise HTTPException(409, "Telegram webhook secret is already in use")
    await db.rollback()
    remote_id, hint = await verify_identity(provider, credentials, client)
    if remote_id != expected_scope:
        raise HTTPException(409, "Rotated credentials belong to a different provider account")
    current = await db.scalar(
        select(MessagingInstallation)
        .where(MessagingInstallation.id == installation_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        current is None
        or current.generation != generation
        or current.status not in {"active", "degraded"}
    ):
        raise HTTPException(409, "Installation changed during verification")
    installation = current
    if installation.operation_status in {"pending", "executing"} or installation.operation_token:
        installation.operation_status = "needs_reconciliation"
        installation.operation_error = "generation_changed"
        installation.operation_token = None
    installation.remote_account_hint = hint
    installation.health_status = "healthy"
    installation.last_checked_at = now()
    installation.encrypted_credentials = credential_cipher().encrypt(
        _credentials_payload(credentials)
    )
    installation.generation += 1
    installation.status = "active"
    installation.updated_at = datetime.now(UTC)
    installation.error_code = None
    installation.webhook_secret_digest = secret_digest
    # A rotated generation invalidates every prior webhook observation.
    installation.webhook_status = "unconfigured"
    installation.last_webhook_at = None
    installation.webhook_observed_generation = None
    await db.execute(
        update(MessagingLink)
        .where(MessagingLink.installation_id == installation.id)
        .values(
            status="requires_repair",
            generation=installation.generation,
            binding_epoch=MessagingLink.binding_epoch + 1,
        )
    )
    await db.execute(
        update(MessagingJob)
        .where(
            MessagingJob.installation_id == installation.id,
            MessagingJob.status.in_(("pending", "generating", "ready_to_send")),
        )
        .values(
            status="cancelled",
            error="credentials_rotated",
            completed_at=now(),
            claim_token=None,
            lease_expires_at=None,
        )
    )
    await db.execute(delete(MessagingPair).where(MessagingPair.installation_id == installation.id))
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
    current = await db.scalar(
        select(MessagingInstallation)
        .where(MessagingInstallation.id == installation.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if current is None:
        raise HTTPException(404, "Provider installation not found")
    await ensure_installation_manager(db, current, actor_user_id)
    installation = current
    identifier, provider = installation.id, installation.provider
    ambiguous_operation = (
        installation.operation_status in {"pending", "executing", "needs_reconciliation"}
        or installation.operation_token is not None
    )
    if ambiguous_operation:
        # A configure already in flight may still register its old callback after
        # any remote delete we issue. Keep local revocation immediate, but leave
        # remote removal to the operator instead of claiming an unverifiable state.
        installation.operation_status = "needs_reconciliation"
        installation.operation_error = "installation_revoked"
        installation.operation_token = None
    expected_callback = (
        f"{settings.MESSAGING_PUBLIC_BASE_URL}/api/v1/messaging/webhooks/{provider}/{identifier}"
        if settings.MESSAGING_PUBLIC_BASE_URL
        else None
    )
    try:
        credentials = (
            installation_credentials(installation) if installation.encrypted_credentials else None
        )
    except Exception:
        credentials = None
    # Reserve the account during deregistration so reinstall cannot race a
    # deleteWebhook call for the same provider account.
    installation.status = "revoking"
    installation.revoked_at = now()
    installation.encrypted_credentials = None
    installation.generation += 1
    installation.webhook_secret_digest = None
    await db.execute(
        update(MessagingLink)
        .where(MessagingLink.installation_id == installation.id)
        .values(status="revoked", binding_epoch=MessagingLink.binding_epoch + 1)
    )
    await db.execute(delete(MessagingPair).where(MessagingPair.installation_id == installation.id))
    await db.execute(
        update(MessagingJob)
        .where(
            MessagingJob.installation_id == installation.id,
            MessagingJob.status.in_(("pending", "generating", "ready_to_send")),
        )
        .values(
            status="cancelled",
            error="installation_revoked",
            completed_at=now(),
            claim_token=None,
            lease_expires_at=None,
        )
    )
    await _audit(db).audit(
        installation.tenant_id or DEPLOYMENT_TENANT,
        None,
        actor_user_id,
        "messaging.installation_revoked",
        {"installation_id": installation.id},
    )
    await db.commit()
    state = "operator_removal_required"
    if not ambiguous_operation and provider == "telegram" and credentials and expected_callback:
        try:
            from .providers import read_telegram_webhook  # noqa: PLC0415

            client = provider_http_client()
            info = await read_telegram_webhook(client, credentials)
            current = info.get("result", {}).get("url") if info else None
            if expected_callback and current == expected_callback:
                response = await client.post(
                    f"https://api.telegram.org/bot{credentials.telegram_token}/deleteWebhook",
                    json={"drop_pending_updates": False},
                )
                if response.is_success and response.json().get("ok"):
                    state = "removed"
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            pass
    await db.execute(
        update(MessagingInstallation)
        .where(MessagingInstallation.id == identifier, MessagingInstallation.status == "revoking")
        .values(status="revoked", webhook_status=state)
    )
    await db.commit()


async def finalize_revocation(
    db: AsyncSession, installation: MessagingInstallation, *, actor_user_id: str | None
) -> None:
    """Finish a stuck local revocation without requiring remote credentials."""
    current = await db.scalar(
        select(MessagingInstallation)
        .where(MessagingInstallation.id == installation.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if current is None:
        raise HTTPException(404, "Provider installation not found")
    await ensure_installation_manager(db, current, actor_user_id)
    if current.status != "revoking":
        raise HTTPException(409, "Installation is not awaiting revocation finalization")
    current.status = "revoked"
    current.webhook_status = "operator_removal_required"
    current.operation_status = "completed"
    current.operation_error = None
    current.operation_kind = None
    current.operation_started_at = None
    current.operation_token = None
    await _audit(db).audit(
        current.tenant_id or DEPLOYMENT_TENANT,
        None,
        actor_user_id,
        "messaging.installation_revocation_finalized",
        {"installation_id": current.id},
    )
    await db.commit()


async def verify_identity(
    provider: str, credentials: ProviderCredentials, client=None
) -> tuple[str, str]:
    """Verify the stable account and canonical destination using authenticated provider data."""
    http = client or provider_http_client()
    if provider == "telegram":
        remote_id, username, error = await discover_telegram_identity(http, credentials)
        if error or not remote_id or not username:
            raise HTTPException(502, "Telegram identity could not be verified")
        return remote_id, f"@{username}"
    from .providers import graph_url, graph_version_matches  # noqa: PLC0415

    try:
        response = await http.get(
            graph_url(credentials).removesuffix("/messages"),
            params={"fields": "id,display_phone_number"},
            headers={"Authorization": f"Bearer {credentials.whatsapp_token}"},
        )
        if response.is_success and not graph_version_matches(response, credentials):
            raise HTTPException(422, "WhatsApp Graph API version is unavailable or changed")
        body = response.json()
        remote_id, display = body.get("id"), body.get("display_phone_number")
        if (
            not response.is_success
            or remote_id != credentials.whatsapp_phone_id
            or not isinstance(display, str)
        ):
            raise ValueError
        canonical = "".join(c for c in display if c.isdigit())
        if not re.fullmatch(r"[1-9]\d{6,14}", canonical, flags=re.ASCII):
            raise ValueError
        supplied = "".join(c for c in credentials.whatsapp_display_number if c.isdigit())
        if supplied and supplied != canonical:
            raise HTTPException(
                422, "WhatsApp display number does not match verified provider data"
            )
        return remote_id, "+" + canonical
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        raise HTTPException(502, "WhatsApp identity could not be verified") from None


async def whatsapp_callback_candidates(
    db: AsyncSession, phone_ids: set[str], fallback_limit: int
) -> list[MessagingInstallation]:
    """Find exact account candidates, with bounded authentication of unknown callbacks."""
    statement = (
        select(MessagingInstallation)
        .where(
            MessagingInstallation.provider == "whatsapp",
            MessagingInstallation.status.in_(("active", "degraded")),
        )
        .order_by(MessagingInstallation.created_at, MessagingInstallation.id)
    )
    if phone_ids:
        rows = list(
            await db.scalars(statement.where(MessagingInstallation.account_scope.in_(phone_ids)))
        )
        if rows:
            return rows
    return list(await db.scalars(statement.limit(fallback_limit)))
