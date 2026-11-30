"""Administrator webhook provisioning against the trusted deployment origin."""

import httpx
from fastapi import HTTPException
from sqlalchemy import update

from backend.core.config import settings
from backend.core.safe_http import validate_url

from .adapters import get_adapter
from .installations import installation_credentials
from .models import MessagingInstallation
from .schemas import WebhookView


def callback_url(row: MessagingInstallation) -> str | None:
    if not settings.MESSAGING_PUBLIC_BASE_URL:
        return None
    validate_url(settings.MESSAGING_PUBLIC_BASE_URL, allowed_hosts=set(), require_allowlist=False)
    return f"{settings.MESSAGING_PUBLIC_BASE_URL}/api/v1/messaging/webhooks/{row.provider}/{row.id}"


async def provision(db, row: MessagingInstallation, *, configure: bool, client=None) -> WebhookView:
    if row.status == "revoked":
        raise HTTPException(409, "Installation is revoked")
    identifier, generation, provider = row.id, row.generation, row.provider
    last_event = row.last_webhook_at
    url = callback_url(row)
    credentials = installation_credentials(row)
    await db.rollback()
    state, error = "unconfigured", "public_callback_unconfigured"
    setup = get_adapter(provider).setup
    if url and setup:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(10, connect=3), trust_env=False, follow_redirects=False
        ) as owned:
            http = client or owned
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
    result = await db.execute(
        update(MessagingInstallation)
        .where(
            MessagingInstallation.id == identifier,
            MessagingInstallation.generation == generation,
            MessagingInstallation.status != "revoked",
        )
        .values(webhook_status=state)
        .returning(MessagingInstallation.id)
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(409, "Installation changed during webhook setup")
    await db.commit()
    return WebhookView(callback_url=url, status=state, last_event_at=last_event, error_code=error)
