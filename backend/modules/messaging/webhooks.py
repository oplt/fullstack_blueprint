"""Administrator webhook provisioning against the trusted deployment origin."""

import asyncio
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select

from backend.core.config import settings
from backend.core.safe_http import validate_url

from .adapters import get_adapter
from .http_client import provider_http_client
from .installations import installation_credentials
from .models import MessagingInstallation, now
from .schemas import WebhookView

OPERATION_STALE_SECONDS = 120


def callback_url(row: MessagingInstallation) -> str | None:
    if not settings.MESSAGING_PUBLIC_BASE_URL:
        return None
    validate_url(settings.MESSAGING_PUBLIC_BASE_URL, allowed_hosts=set(), require_allowlist=False)
    return f"{settings.MESSAGING_PUBLIC_BASE_URL}/api/v1/messaging/webhooks/{row.provider}/{row.id}"


def _view(row: MessagingInstallation, *, url: str | None, error: str | None) -> WebhookView:
    return WebhookView(
        callback_url=url,
        status=row.webhook_status,
        last_event_at=row.last_webhook_at,
        error_code=error,
        generation=row.generation,
        observed_generation=row.webhook_observed_generation,
        operation_status=row.operation_status,
        operation_error=row.operation_error,
    )


async def _reserve_operation(
    db, row: MessagingInstallation, *, kind: str
) -> tuple[MessagingInstallation, str | None]:
    """Take a short operation lease without holding a transaction during HTTP."""
    current = await db.scalar(
        select(MessagingInstallation)
        .where(MessagingInstallation.id == row.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if current is None or current.status in {"revoking", "revoked"}:
        raise HTTPException(409, "Installation is revoked")
    if current.operation_status in {"pending", "executing"} and current.operation_started_at:
        age = now() - current.operation_started_at
        if age < timedelta(seconds=OPERATION_STALE_SECONDS):
            raise HTTPException(409, "A webhook operation is already in progress")
    url = callback_url(current)
    installation_credentials(current)
    current.operation_kind = kind
    current.operation_status = "executing"
    current.operation_generation = current.generation
    current.operation_started_at = now()
    current.operation_error = None
    await db.commit()
    return current, url


async def _finish_operation(
    db,
    identifier: str,
    generation: int,
    *,
    url: str | None,
    state: str,
    error: str | None,
) -> WebhookView:
    current = await db.scalar(
        select(MessagingInstallation)
        .where(MessagingInstallation.id == identifier)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if current is None:
        raise HTTPException(409, "Installation changed during webhook setup")
    if current.generation != generation or current.status in {"revoking", "revoked"}:
        current.operation_status = "needs_reconciliation"
        current.operation_error = (
            "installation_revoked"
            if current.status in {"revoking", "revoked"}
            else "generation_changed"
        )
        await db.commit()
        raise HTTPException(
            409, "Installation changed during webhook setup; reconcile the remote webhook"
        )
    current.webhook_status = state
    current.operation_status = "completed"
    current.operation_error = error
    current.operation_kind = None
    current.operation_started_at = None
    await db.commit()
    return _view(current, url=url, error=error)


async def _mark_needs_reconciliation(db, identifier: str, generation: int, code: str) -> None:
    current = await db.scalar(
        select(MessagingInstallation)
        .where(MessagingInstallation.id == identifier)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if current is None:
        return
    current.operation_status = "needs_reconciliation"
    current.operation_generation = generation
    current.operation_error = code
    await db.commit()


async def provision(db, row: MessagingInstallation, *, configure: bool, client=None) -> WebhookView:
    current, url = await _reserve_operation(db, row, kind="configure" if configure else "inspect")
    identifier, generation, provider = current.id, current.generation, current.provider
    last_event = current.last_webhook_at
    credentials = installation_credentials(current)
    state, error = "unconfigured", "public_callback_unconfigured"
    setup = get_adapter(provider).setup
    try:
        if url and setup:
            http = client or provider_http_client()
            ok, error = (
                await setup.configure(http, credentials, identifier) if configure else (True, None)
            )
            info = await setup.inspect(http, credentials) if ok else None
            result = info.get("result") if isinstance(info, dict) else None
            matches = isinstance(result, dict) and result.get("url") == url
            state = "configured" if matches else "mismatch"
            error = None if matches else error or "webhook_verification_failed"
        elif url:
            state = "observed" if last_event else "manual_setup_required"
            error = None
    except asyncio.CancelledError:
        raise
    except Exception:
        await _mark_needs_reconciliation(db, identifier, generation, "webhook_operation_failed")
        raise HTTPException(
            503, "Webhook operation outcome is uncertain; reconcile the remote webhook"
        ) from None
    return await _finish_operation(
        db,
        identifier,
        generation,
        url=url,
        state=state,
        error=error,
    )


async def reconcile(db, row: MessagingInstallation, *, client=None) -> WebhookView:
    """Read-only reconciliation of remote webhook state."""
    if row.status in {"revoking", "revoked"}:
        raise HTTPException(409, "Use finalize-revocation for a revoked installation")
    return await provision(db, row, configure=False, client=client)
