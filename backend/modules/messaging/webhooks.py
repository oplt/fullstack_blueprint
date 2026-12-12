"""Administrator webhook provisioning against the trusted deployment origin."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.safe_http import validate_url
from backend.modules.integrations.service import IntegrationRegistry

from .adapters import get_adapter
from .http_client import provider_http_client
from .installations import installation_credentials, rotate_installation
from .models import MessagingInstallation, now, uid
from .providers import ProviderCredentials
from .schemas import WebhookView

logger = logging.getLogger(__name__)
OPERATION_STALE_SECONDS = 120
OPERATION_TIMEOUT_SECONDS = 60


@dataclass(frozen=True, slots=True)
class OperationContext:
    installation_id: str
    token: str
    generation: int
    kind: str
    started_at: datetime
    provider: str
    url: str | None
    credentials: ProviderCredentials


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


def _owns_operation(row: MessagingInstallation, operation: OperationContext) -> bool:
    """Exact predicate: operation owns the slot only if token, generation, kind match
    AND the row still holds the executing status. This prevents older completions from
    mutating newer operations that were reserved under the same generation."""
    return (
        row.operation_token == operation.token
        and row.operation_generation == operation.generation
        and row.operation_kind == operation.kind
        and row.operation_status == "executing"
    )


async def _audit_superseded(db, snapshot: dict, operation: OperationContext) -> None:
    """Best-effort evidence that an old remote operation tried to write state."""
    try:
        await IntegrationRegistry(db).audit(
            snapshot.get("tenant_id") or "deployment",
            None,
            snapshot.get("owner_user_id"),
            "messaging.webhook_operation_superseded",
            {
                "installation_id": operation.installation_id,
                "operation_kind": operation.kind,
                "operation_generation": operation.generation,
            },
        )
        await db.commit()
    except Exception:
        await db.rollback()
        logger.warning(
            "Messaging stale webhook completion audit failed for installation %s",
            operation.installation_id,
        )


async def _lock_installation(db, identifier: str) -> MessagingInstallation | None:
    return await db.scalar(
        select(MessagingInstallation)
        .where(MessagingInstallation.id == identifier)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def _reserve_operation(db, row: MessagingInstallation, *, kind: str) -> OperationContext:
    """Take a short, uniquely fenced operation lease without holding a transaction during HTTP."""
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
    credentials = installation_credentials(current)
    started_at = now()
    token = str(uid())
    current.operation_kind = kind
    current.operation_status = "executing"
    current.operation_generation = current.generation
    current.operation_started_at = started_at
    current.operation_token = token
    current.operation_error = None
    operation = OperationContext(
        installation_id=current.id,
        token=token,
        generation=current.generation,
        kind=kind,
        started_at=started_at,
        provider=current.provider,
        url=url,
        credentials=credentials,
    )
    await db.commit()
    return operation


async def _finish_operation(
    db,
    operation: OperationContext,
    *,
    state: str | None,
    error: str | None,
) -> WebhookView:
    current = await _lock_installation(db, operation.installation_id)
    if current is None:
        await db.rollback()
        raise HTTPException(409, "Installation changed during webhook setup")
    # Strict ownership: only the operation with matching token, generation and kind
    # that still holds the executing status may finalize. Anything else is a stale
    # completion that must not mutate the row.
    if not _owns_operation(current, operation):
        snapshot = {
            "tenant_id": current.tenant_id,
            "owner_user_id": current.owner_user_id,
        }
        await db.rollback()
        await _audit_superseded(db, snapshot, operation)
        raise HTTPException(409, "Webhook operation was superseded")
    # Generation or status change means the slot belongs to a newer operation;
    # do not mutate the current row, just reject.
    if current.generation != operation.generation or current.status in {"revoking", "revoked"}:
        await db.rollback()
        await _audit_superseded(
            db,
            {"tenant_id": current.tenant_id, "owner_user_id": current.owner_user_id},
            operation,
        )
        raise HTTPException(
            409, "Installation changed during webhook setup; reconcile the remote webhook"
        )
    # Observation may have advanced while the remote HTTP call was in flight.
    # Decide from the locked current row, never the reservation snapshot.
    if state is None:
        state = "observed" if current.last_webhook_at else "manual_setup_required"
    current.webhook_status = state
    current.operation_status = "completed"
    current.operation_error = error
    current.operation_kind = None
    current.operation_started_at = None
    current.operation_token = None
    await db.commit()
    return _view(current, url=operation.url, error=error)


async def _mark_needs_reconciliation(db, operation: OperationContext, code: str) -> bool:
    """Mark uncertainty only while this exact operation still owns the slot.
    Never mutate a row that is no longer owned by this operation."""
    current = await _lock_installation(db, operation.installation_id)
    if current is None:
        await db.rollback()
        return False
    if not _owns_operation(current, operation):
        snapshot = {
            "tenant_id": current.tenant_id,
            "owner_user_id": current.owner_user_id,
        }
        await db.rollback()
        await _audit_superseded(db, snapshot, operation)
        return False
    current.operation_status = "needs_reconciliation"
    current.operation_generation = operation.generation
    current.operation_error = code
    current.operation_token = None
    await db.commit()
    return True


async def provision(db, row: MessagingInstallation, *, configure: bool, client=None) -> WebhookView:
    operation = await _reserve_operation(db, row, kind="configure" if configure else "inspect")
    state: str | None
    error: str | None
    state, error = "unconfigured", "public_callback_unconfigured"
    setup = get_adapter(operation.provider).setup
    try:
        if operation.url and setup:
            http = client or provider_http_client()
            async with asyncio.timeout(OPERATION_TIMEOUT_SECONDS):
                ok, error = (
                    await setup.configure(http, operation.credentials, operation.installation_id)
                    if configure
                    else (True, None)
                )
                info = await setup.inspect(http, operation.credentials) if ok else None
            result = info.get("result") if isinstance(info, dict) else None
            matches = isinstance(result, dict) and result.get("url") == operation.url
            state = "configured" if matches else "mismatch"
            error = None if matches else error or "webhook_verification_failed"
        elif operation.url:
            # Finalize from the locked row so a webhook observed during this
            # operation is not overwritten by a stale manual-setup snapshot.
            state = None
            error = None
    except asyncio.CancelledError:
        raise
    except Exception:
        if not await _mark_needs_reconciliation(db, operation, "webhook_operation_failed"):
            raise HTTPException(409, "Webhook operation was superseded") from None
        raise HTTPException(
            503, "Webhook operation outcome is uncertain; reconcile the remote webhook"
        ) from None
    return await _finish_operation(
        db,
        operation,
        state=state,
        error=error,
    )


async def rotate_and_provision(
    db: AsyncSession, row: MessagingInstallation, credentials: ProviderCredentials, actor_id: str
) -> None:
    await rotate_installation(db, row, credentials, actor_user_id=actor_id)
    await provision(db, row, configure=True)
    await db.refresh(row)


async def reconcile(db, row: MessagingInstallation, *, client=None) -> WebhookView:
    """Read-only reconciliation of remote webhook state."""
    if row.status in {"revoking", "revoked"}:
        raise HTTPException(409, "Use finalize-revocation for a revoked installation")
    return await provision(db, row, configure=False, client=client)
