import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.core.rate_limit import check_rate_limit
from backend.modules.identity.dependencies import get_current_user
from backend.modules.identity.models import User

from . import service
from .adapters import get_adapter, registered_providers
from .diagnostics import QueueDiagnostics
from .envelopes import BatchTooLarge, InvalidEnvelope, whatsapp_values
from .installations import (
    ResolvedInstallation,
    active_installations,
    create_installation,
    ensure_installation_manager,
    finalize_revocation,
    installation_credentials,
    list_installations,
    resolve_installation,
    revoke_installation,
    rotate_installation,
    test_installation,
)
from .models import MessagingInstallation, MessagingJob, MessagingLink, now
from .providers import (
    NormalizedBatch,
    Provider,
    configured,
    equals,
)
from .schemas import (
    Channel,
    Direction,
    IngestionResult,
    InstallationCreate,
    InstallationRotate,
    InstallationTestResult,
    InstallationView,
    JobResponse,
    JobStatus,
    MessagePage,
    MessagingHealth,
    PairRequest,
    PairResponse,
    PairStatus,
    PairView,
    ProviderHealth,
    ResendRequest,
    SendRequest,
    WebhookView,
)
from .webhooks import provision, reconcile

logger = logging.getLogger(__name__)
CHALLENGE_MAX_LENGTH = 128
WEBHOOK_PATH_PREFIX = "/api/v1/messaging/webhooks"
TELEGRAM_SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"  # noqa: S105 - header name
WHATSAPP_SIGNATURE_HEADER = "X-Hub-Signature-256"


def no_store(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(tags=["messaging"], dependencies=[Depends(no_store)])


async def raw_body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > settings.MESSAGING_MAX_BODY_BYTES:
            raise HTTPException(413, "Webhook too large")
    return bytes(data)


def parse_body(raw: bytes) -> dict:
    try:
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError
        return body
    except (ValueError, UnicodeError, RecursionError):
        logger.warning("Messaging webhook rejected: invalid JSON envelope")
        raise HTTPException(400, "Invalid webhook") from None


async def admin_user(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Administrator access required")
    return user


async def _limit_provider_probe(admin: User) -> None:
    await check_rate_limit(f"messaging:provider-probe:{admin.id}", 10, 300)


def installation_view(row: MessagingInstallation) -> InstallationView:
    return InstallationView(
        id=row.id,
        provider=row.provider,  # type: ignore[arg-type]
        label=row.label,
        status=row.status,
        health_status=row.health_status,
        generation=row.generation,
        scope=row.scope,  # type: ignore[arg-type]
        organization_id=row.organization_id,
        project_id=row.project_id,
        allow_text=row.allow_text,
        remote_account_hint=row.remote_account_hint,
        webhook_secret_configured=bool(row.webhook_secret_digest),
        webhook_path=f"{WEBHOOK_PATH_PREFIX}/{row.provider}/{row.id}",
        callback_url=f"{settings.MESSAGING_PUBLIC_BASE_URL}{WEBHOOK_PATH_PREFIX}/{row.provider}/{row.id}"
        if settings.MESSAGING_PUBLIC_BASE_URL
        else None,
        last_checked_at=row.last_checked_at,
        created_at=row.created_at,
        error_code=row.error_code,
        webhook_status=row.webhook_status,
        last_webhook_at=row.last_webhook_at,
        webhook_observed_generation=row.webhook_observed_generation,
        operation_status=row.operation_status,
        operation_error=row.operation_error,
    )


@router.post("/readiness/test", response_model=bool)
async def test_ai_readiness(
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    await check_rate_limit(f"messaging:readiness-test:{user.id}", 3, 300)
    return await service.test_ai_readiness(db, user)


@router.get("/readiness", response_model=list[str])
async def ai_readiness(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.ai_readiness(db, user.id)


@router.get("/channels", response_model=list[Channel])
async def channels(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.list_channels(db, user.id)


@router.post("/pair", response_model=PairResponse)
async def pair(
    payload: PairRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    await check_rate_limit(f"messaging:pair:{user.id}", 5, 300)
    token, expiry, pair_id, destination = await service.create_pair(
        db, user.id, payload.provider, payload.installation_id
    )
    return PairResponse(
        pair_id=pair_id, command=f"/link {token}", destination=destination, expires_at=expiry
    )


@router.get("/pair/current/{provider}", response_model=PairView | None)
async def current_pair_view(
    provider: Provider, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    row = await service.current_pair(db, user.id, provider)
    if row is None:
        return None
    return PairView(
        pair_id=row.digest,
        provider=provider,
        status=cast(PairStatus, row.status),
        expires_at=row.expires_at,
        remote_address_hint=_hint(row.remote_address),
        remote_name=row.remote_name if row.status == "pending_confirmation" else None,
    )


@router.get("/pair/{pair_id}", response_model=PairView)
async def pair_view(
    pair_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    pair = await service.pair_status(db, user.id, pair_id)
    return PairView(
        pair_id=pair.digest,
        provider=pair.provider,  # type: ignore[arg-type]
        status=cast(PairStatus, pair.status),
        expires_at=pair.expires_at,
        remote_address_hint=_hint(pair.remote_address),
        remote_name=pair.remote_name if pair.status == "pending_confirmation" else None,
    )


@router.post("/pair/{pair_id}/confirm", status_code=204)
async def pair_confirm(
    pair_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await check_rate_limit(f"messaging:pair-confirm:{user.id}", 10, 300)
    await service.confirm_pair(db, user.id, pair_id)
    return Response(status_code=204)


@router.delete("/pair/{pair_id}", status_code=204)
async def pair_cancel(
    pair_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await service.cancel_pair(db, user.id, pair_id)
    return Response(status_code=204)


@router.delete("/channels/{provider}", status_code=204)
async def disconnect(
    provider: Provider, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    await service.revoke(db, user.id, provider)
    return Response(status_code=204)


@router.post("/messages", response_model=JobResponse, status_code=202)
async def send(
    payload: SendRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    await check_rate_limit(f"messaging:send:{user.id}", 20, 60)
    return await service.queue_outbound(
        db,
        user_id=user.id,
        provider=payload.provider,
        text=payload.text,
        request_id=str(payload.request_id),
        binding_id=payload.binding_id,
    )


@router.get("/messages", response_model=MessagePage)
async def messages(  # noqa: PLR0913, PLR0917
    limit: int = 25,
    cursor: str | None = None,
    provider: Provider | None = None,
    direction: Direction | None = None,
    status: JobStatus | None = None,
    installation_id: UUID | None = None,
    delivery_status: Literal["accepted", "delivered", "read", "failed", "uncertain"] | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return await service.list_messages(
        db,
        user.id,
        limit=limit,
        cursor=cursor,
        provider=provider,
        direction=direction,
        status=status,
        installation_id=str(installation_id) if installation_id else None,
        delivery_status=delivery_status,
    )


@router.post("/messages/{job_id}/resend", response_model=JobResponse, status_code=202)
async def resend_message(
    job_id: str,
    payload: ResendRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await check_rate_limit(f"messaging:resend:{user.id}", 10, 60)
    job = await service.resend_message(
        db,
        user_id=user.id,
        job_id=job_id,
        request_id=str(payload.request_id),
        binding_id=payload.binding_id,
        acknowledge_duplicate=payload.acknowledge_duplicate,
    )
    return JobResponse.model_validate(job).model_copy(
        update={"binding_id": f"{job.link_id}:{job.binding_epoch}"}
    )


@router.post("/messages/{job_id}/cancel", response_model=JobResponse)
async def cancel_message(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await check_rate_limit(f"messaging:cancel:{user.id}", 20, 60)
    job = await service.cancel_message(db, user_id=user.id, job_id=job_id)
    return JobResponse.model_validate(job).model_copy(
        update={"binding_id": f"{job.link_id}:{job.binding_epoch}"}
    )


@router.get("/diagnostics", response_model=QueueDiagnostics)
async def diagnostics(db: AsyncSession = Depends(get_db), _admin: User = Depends(admin_user)):
    return await service.queue_diagnostics(db)


@router.get("/installations", response_model=list[InstallationView])
async def installations(db: AsyncSession = Depends(get_db), _admin: User = Depends(admin_user)):
    return [installation_view(row) for row in await list_installations(db)]


@router.post("/installations", response_model=InstallationView, status_code=201)
async def create_installation_route(
    payload: InstallationCreate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(admin_user),
):
    await check_rate_limit(f"messaging:installation:{admin.id}", 10, 3600)
    credentials = payload.to_credentials()
    row = await create_installation(
        db,
        provider=payload.provider,
        credentials=credentials,
        label=payload.label,
        owner_user_id=admin.id,
        scope=payload.scope,
        organization_id=payload.organization_id,
        project_id=payload.project_id,
        allow_text=payload.allow_text,
    )
    identifier = row.id
    await provision(db, row, configure=True)
    row = await service.installation_or_404(db, identifier)
    return installation_view(row)


@router.post("/installations/{installation_id}/test", response_model=InstallationTestResult)
async def test_installation_route(
    installation_id: str,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(admin_user),
):
    await _limit_provider_probe(admin)
    row = await service.installation_or_404(db, installation_id)
    await ensure_installation_manager(db, row, admin.id)
    healthy = await test_installation(db, row)
    return InstallationTestResult(
        healthy=healthy, error_code=None if healthy else "health_check_failed"
    )


@router.post("/installations/{installation_id}/rotate", response_model=InstallationView)
async def rotate_installation_route(
    installation_id: str,
    payload: InstallationRotate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(admin_user),
):
    await _limit_provider_probe(admin)
    row = await service.installation_or_404(db, installation_id)
    if payload.expected_generation is not None and row.generation != payload.expected_generation:
        raise HTTPException(409, "Installation changed; reload before rotating")
    await rotate_installation(db, row, payload.to_credentials(), actor_user_id=admin.id)
    await provision(db, row, configure=True)
    await db.refresh(row)
    return installation_view(row)


@router.post("/installations/{installation_id}/webhook", response_model=WebhookView)
async def configure_webhook(
    installation_id: str, db: AsyncSession = Depends(get_db), admin: User = Depends(admin_user)
):
    await _limit_provider_probe(admin)
    row = await service.installation_or_404(db, installation_id)
    await ensure_installation_manager(db, row, admin.id)
    return await provision(db, row, configure=True)


@router.get("/installations/{installation_id}/webhook", response_model=WebhookView)
async def inspect_webhook(
    installation_id: str, db: AsyncSession = Depends(get_db), admin: User = Depends(admin_user)
):
    await _limit_provider_probe(admin)
    row = await service.installation_or_404(db, installation_id)
    await ensure_installation_manager(db, row, admin.id)
    return await provision(db, row, configure=False)


@router.post("/installations/{installation_id}/webhook/reconcile", response_model=WebhookView)
async def reconcile_webhook(
    installation_id: str,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(admin_user),
):
    await _limit_provider_probe(admin)
    row = await service.installation_or_404(db, installation_id)
    await ensure_installation_manager(db, row, admin.id)
    return await reconcile(db, row)


@router.post("/installations/{installation_id}/revocation/finalize", status_code=204)
async def finalize_revocation_route(
    installation_id: str,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(admin_user),
):
    row = await service.installation_or_404(db, installation_id)
    await finalize_revocation(db, row, actor_user_id=admin.id)
    return Response(status_code=204)


@router.delete("/installations/{installation_id}", status_code=204)
async def revoke_installation_route(
    installation_id: str,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(admin_user),
):
    row = await service.installation_or_404(db, installation_id)
    await revoke_installation(db, row, actor_user_id=admin.id)
    return Response(status_code=204)


@router.get("/health", response_model=MessagingHealth)
async def messaging_health(
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    reasons = await service.ai_readiness(db, user.id)
    rows = await db.execute(
        select(
            MessagingInstallation.provider,
            func.count(),
            func.bool_or(MessagingInstallation.health_status == "healthy"),
            func.bool_or(MessagingInstallation.health_status == "unhealthy"),
            func.bool_or(MessagingInstallation.webhook_status == "configured"),
            func.bool_or(MessagingInstallation.webhook_status == "observed"),
            func.bool_or(MessagingInstallation.webhook_status == "mismatch"),
        )
        .where(MessagingInstallation.status.in_(("active", "degraded")))
        .group_by(MessagingInstallation.provider)
    )
    installations = {
        provider: (count, healthy, unhealthy, configured_webhook, observed, mismatch)
        for provider, count, healthy, unhealthy, configured_webhook, observed, mismatch in rows
    }
    links = (await db.scalars(select(MessagingLink).where(MessagingLink.user_id == user.id))).all()
    by_provider = {link.provider: link for link in links if link.status == "active"}
    selected_ids = {link.installation_id for link in by_provider.values() if link.installation_id}
    selected_rows = {}
    if selected_ids:
        selected_rows = {
            row.id: row
            for row in (
                await db.scalars(
                    select(MessagingInstallation).where(MessagingInstallation.id.in_(selected_ids))
                )
            ).all()
        }
    providers = []
    for provider in registered_providers():
        link = by_provider.get(provider)
        selected = selected_rows.get(link.installation_id) if link else None
        providers.append(_provider_health(provider, installations.get(provider), link, selected))
    if not any(item.credential_status != "unconfigured" for item in providers):
        reasons.append("provider_not_configured")
    oldest = await db.scalar(
        select(func.min(MessagingJob.created_at)).where(
            MessagingJob.status.in_(("pending", "generating", "ready_to_send", "sending"))
        )
    )
    return MessagingHealth(
        enabled=settings.MESSAGING_ENABLED,
        whatsapp_rollout_acknowledged=settings.MESSAGING_WHATSAPP_ROLLOUT_ACKNOWLEDGED,
        resend_enabled=settings.MESSAGING_RESEND_ENABLED,
        cancel_enabled=settings.MESSAGING_CANCEL_ENABLED,
        worker_healthy=await _worker_healthy(),
        installations=sum(item[0] for item in installations.values()),
        degraded_reasons=reasons,
        processing_policy_allowed=service.external_delivery_allowed(),
        local_inference_ready=not any(
            reason in reasons
            for reason in (
                "trusted_local_ai_required",
                "ai_module_disabled",
                "publish_active_messaging_prompt",
                "user_message_placeholder_required_in_user_role_only",
            )
        ),
        oldest_queue_seconds=max(0, int((now() - oldest).total_seconds())) if oldest else 0,
        providers=providers,
    )


def _provider_health(
    provider: Provider,
    state: tuple | None,
    link: MessagingLink | None,
    selected: MessagingInstallation | None = None,
) -> ProviderHealth:
    if selected is not None:
        credential_status = (
            selected.health_status
            if selected.health_status in {"healthy", "unhealthy"}
            else "unverified"
        )
        webhook_stale = bool(
            selected.webhook_observed_generation is not None
            and selected.webhook_observed_generation != selected.generation
        )
        webhook_status = (
            "mismatch"
            if webhook_stale
            or selected.webhook_status == "mismatch"
            or selected.operation_status == "needs_reconciliation"
            else selected.webhook_status
        )
        return ProviderHealth(
            provider=provider,
            credential_status=credential_status,
            webhook_status=webhook_status,
            linked=True,
            window_open=service.window_open(link) if link else None,
            selected_installation_id=selected.id,
            webhook_stale=webhook_stale,
            operation_status=selected.operation_status,
            last_checked_at=selected.last_checked_at,
            last_webhook_at=selected.last_webhook_at,
        )
    _, healthy, unhealthy, configured_webhook, observed, mismatch = state or (
        0,
        False,
        False,
        False,
        False,
        False,
    )
    credential_status = (
        "unhealthy"
        if unhealthy
        else "healthy"
        if healthy
        else "unverified"
        if state or configured(provider)
        else "unconfigured"
    )
    webhook_status = (
        "mismatch"
        if mismatch
        else "configured"
        if configured_webhook
        else "observed"
        if observed
        else "unknown"
    )
    return ProviderHealth(
        provider=provider,
        credential_status=credential_status,
        webhook_status=webhook_status,
        linked=link is not None,
        window_open=service.window_open(link) if link else None,
        selected_installation_id=link.installation_id if link else None,
    )


def _timestamp(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


async def _worker_healthy() -> bool:
    """Heartbeat must be recent and maintenance must have progressed."""
    max_heartbeat_age = max(60, settings.MESSAGING_WORKER_HEARTBEAT_SECONDS * 3)
    max_recovery_age = max(120, settings.MESSAGING_LEASE_SECONDS * 2)
    try:
        from backend.core.cache import get_redis_client  # noqa: PLC0415

        redis = get_redis_client()
        async with asyncio.timeout(2):
            async for key in redis.scan_iter(match="ga:messaging:worker:health:*"):
                raw = await redis.get(key)
                if not raw:
                    continue
                try:
                    payload = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                if not isinstance(payload, dict):
                    continue
                heartbeat = _timestamp(payload.get("heartbeat_at"))
                recovery = _timestamp(payload.get("recovery_at"))
                if heartbeat is None or recovery is None:
                    continue
                current = datetime.now(UTC)
                if (current - heartbeat).total_seconds() > max_heartbeat_age:
                    continue
                if (current - recovery).total_seconds() > max_recovery_age:
                    continue
                return True
    except Exception:
        return False
    return False


def _hint(address: str | None) -> str | None:
    return "••••" + address[-4:] if address else None


async def _ingest(
    db: AsyncSession,
    resolved: ResolvedInstallation,
    batch: NormalizedBatch,
) -> IngestionResult:
    try:
        summary = await service.ingest_events(db, resolved, batch)
    except DBAPIError as exc:
        logger.error("Messaging inbox persistence failed")
        raise HTTPException(503, "Messaging inbox temporarily unavailable") from exc
    return IngestionResult(**summary.as_dict())


async def _resolve_telegram(request: Request, db: AsyncSession) -> ResolvedInstallation:
    secret = request.headers.get(TELEGRAM_SECRET_HEADER, "")
    resolved = await resolve_installation(db, "telegram", webhook_secret=secret)
    if resolved is None:
        raise HTTPException(403, "Invalid webhook authentication")
    return resolved


@router.post("/webhooks/telegram", response_model=IngestionResult)
async def telegram(request: Request, db: AsyncSession = Depends(get_db)):
    if not settings.MESSAGING_ENABLED:
        raise HTTPException(404, "Channel unavailable")
    try:
        resolved = await _resolve_telegram(request, db)
        batch = get_adapter("telegram").normalize(
            parse_body(await raw_body(request)),
            resolved.credentials,
            settings.MESSAGING_MAX_EVENTS,
        )
    except DBAPIError as exc:
        logger.error("Messaging webhook authentication failed")
        raise HTTPException(503, "Messaging inbox temporarily unavailable") from exc
    return await _ingest(db, resolved, batch)


@router.post("/webhooks/telegram/{installation_id}", response_model=IngestionResult)
async def telegram_installation(
    installation_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    if not settings.MESSAGING_ENABLED:
        raise HTTPException(404, "Channel unavailable")
    try:
        secret = request.headers.get(TELEGRAM_SECRET_HEADER, "")
        resolved = await resolve_installation(
            db, "telegram", installation_id=installation_id, webhook_secret=secret
        )
        if resolved is None:
            raise HTTPException(403, "Invalid webhook authentication")
        batch = get_adapter("telegram").normalize(
            parse_body(await raw_body(request)),
            resolved.credentials,
            settings.MESSAGING_MAX_EVENTS,
        )
    except DBAPIError as exc:
        logger.error("Messaging webhook authentication failed")
        raise HTTPException(503, "Messaging inbox temporarily unavailable") from exc
    return await _ingest(db, resolved, batch)


async def _whatsapp_challenge(
    request: Request, db: AsyncSession, installation_id: str | None
) -> PlainTextResponse:
    if not settings.MESSAGING_ENABLED or not settings.MESSAGING_WHATSAPP_ENABLED:
        raise HTTPException(404, "Channel unavailable")
    query = request.query_params
    challenge = query.get("hub.challenge", "")
    verify_token = query.get("hub.verify_token", "")
    resolved = await resolve_installation(
        db, "whatsapp", installation_id=installation_id, verify_token=verify_token
    )
    if (
        resolved is None
        or query.get("hub.mode") != "subscribe"
        or not equals(verify_token, resolved.verify_token)
        or not challenge.isdigit()
        or len(challenge) > CHALLENGE_MAX_LENGTH
    ):
        raise HTTPException(403, "Invalid webhook verification")
    return PlainTextResponse(challenge)


@router.get("/webhooks/whatsapp", response_class=PlainTextResponse)
async def whatsapp_challenge(request: Request, db: AsyncSession = Depends(get_db)):
    return await _whatsapp_challenge(request, db, None)


@router.get("/webhooks/whatsapp/{installation_id}", response_class=PlainTextResponse)
async def whatsapp_challenge_installation(
    installation_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    return await _whatsapp_challenge(request, db, installation_id)


async def _whatsapp_app_partitions(
    db: AsyncSession, raw: bytes, signature: str, phone_ids: set[str]
) -> tuple[list[ResolvedInstallation], int] | None:
    """Authenticate one Meta app signature, then partition known phone IDs.

    Returns None when no active installation's app secret validates the
    signature. Unknown phone IDs under a valid app are ignored rather than
    rejecting the whole callback.
    """
    rows = await active_installations(db, "whatsapp")
    credentials_by_id = {}
    verified_secret = None
    for row in rows:
        try:
            credentials = installation_credentials(row)
        except HTTPException:
            continue
        credentials_by_id[row.id] = credentials
        if get_adapter("whatsapp").authenticate(raw, signature, credentials):
            verified_secret = credentials.whatsapp_app_secret
            break
    if verified_secret is None:
        return None
    partitions = []
    known: set[str] = set()
    for row in rows:
        credentials = credentials_by_id.get(row.id)
        if credentials is None:
            try:
                credentials = installation_credentials(row)
            except HTTPException:
                continue
        if not equals(credentials.whatsapp_app_secret, verified_secret):
            continue
        if row.account_scope not in phone_ids:
            continue
        known.add(row.account_scope)
        partitions.append(ResolvedInstallation("whatsapp", row, credentials, "", ""))
    return partitions, len(phone_ids - known)


async def _whatsapp_ingest(
    request: Request, db: AsyncSession, installation_id: str | None
) -> IngestionResult:
    if not settings.MESSAGING_ENABLED or not settings.MESSAGING_WHATSAPP_ENABLED:
        raise HTTPException(404, "Channel unavailable")
    raw = await raw_body(request)
    payload = parse_body(raw)
    try:
        phone_ids = _whatsapp_phone_ids(payload)
    except BatchTooLarge as exc:
        raise HTTPException(413, "Webhook event limit exceeded") from exc
    except InvalidEnvelope as exc:
        raise HTTPException(400, "Invalid WhatsApp envelope") from exc
    signature = request.headers.get(WHATSAPP_SIGNATURE_HEADER, "")
    unknown_phone_ids = 0
    try:
        if installation_id:
            resolved = await resolve_installation(
                db,
                "whatsapp",
                installation_id=installation_id,
                raw=raw,
                signature=signature,
                phone_ids=phone_ids,
            )
            if resolved is None:
                raise HTTPException(403, "Invalid webhook authentication")
            partitions = [resolved]
        else:
            authenticated = await _whatsapp_app_partitions(db, raw, signature, phone_ids)
            if authenticated is None:
                raise HTTPException(403, "Invalid webhook authentication")
            partitions, unknown_phone_ids = authenticated
    except DBAPIError as exc:
        logger.error("Messaging webhook authentication failed")
        raise HTTPException(503, "Messaging inbox temporarily unavailable") from exc
    if not partitions and not unknown_phone_ids:
        raise HTTPException(400, "WhatsApp phone number id is missing")
    summary = service.IngestSummary(ignored=unknown_phone_ids)
    for resolved in partitions:
        batch = get_adapter("whatsapp").normalize(
            payload, resolved.credentials, settings.MESSAGING_MAX_EVENTS
        )
        result = await _ingest(db, resolved, batch)
        summary = summary.merge(service.IngestSummary(**result.model_dump()))
    return IngestionResult(**summary.as_dict())


def _whatsapp_phone_ids(payload: dict) -> set[str]:
    return {
        value["metadata"]["phone_number_id"]
        for value in whatsapp_values(payload, settings.MESSAGING_MAX_EVENTS)
    }


@router.post("/webhooks/whatsapp", response_model=IngestionResult)
async def whatsapp(request: Request, db: AsyncSession = Depends(get_db)):
    return await _whatsapp_ingest(request, db, None)


@router.post("/webhooks/whatsapp/{installation_id}", response_model=IngestionResult)
async def whatsapp_installation(
    installation_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    return await _whatsapp_ingest(request, db, installation_id)
