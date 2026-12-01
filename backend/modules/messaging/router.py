import asyncio
import json
import logging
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
    create_installation,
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
    SendRequest,
    WebhookView,
)
from .webhooks import provision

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
    await rotate_installation(db, row, payload.to_credentials())
    await provision(db, row, configure=True)
    await db.refresh(row)
    return installation_view(row)


@router.post("/installations/{installation_id}/webhook", response_model=WebhookView)
async def configure_webhook(
    installation_id: str, db: AsyncSession = Depends(get_db), admin: User = Depends(admin_user)
):
    await _limit_provider_probe(admin)
    return await provision(
        db, await service.installation_or_404(db, installation_id), configure=True
    )


@router.get("/installations/{installation_id}/webhook", response_model=WebhookView)
async def inspect_webhook(
    installation_id: str, db: AsyncSession = Depends(get_db), admin: User = Depends(admin_user)
):
    await _limit_provider_probe(admin)
    return await provision(
        db, await service.installation_or_404(db, installation_id), configure=False
    )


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
    providers = [
        _provider_health(provider, installations.get(provider), by_provider.get(provider))
        for provider in registered_providers()
    ]
    if not any(item.credential_status != "unconfigured" for item in providers):
        reasons.append("provider_not_configured")
    oldest = await db.scalar(
        select(func.min(MessagingJob.created_at)).where(
            MessagingJob.status.in_(("pending", "generating", "ready_to_send", "sending"))
        )
    )
    return MessagingHealth(
        enabled=settings.MESSAGING_ENABLED,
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
    provider: Provider, state: tuple | None, link: MessagingLink | None
) -> ProviderHealth:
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
    )


async def _worker_healthy() -> bool:
    try:
        from backend.core.cache import get_redis_client  # noqa: PLC0415

        async with asyncio.timeout(2):
            async for _key in get_redis_client().scan_iter(match="ga:messaging:worker:health:*"):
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
    resolved = await _resolve_telegram(request, db)
    batch = get_adapter("telegram").normalize(
        parse_body(await raw_body(request)), resolved.credentials, settings.MESSAGING_MAX_EVENTS
    )
    return await _ingest(db, resolved, batch)


@router.post("/webhooks/telegram/{installation_id}", response_model=IngestionResult)
async def telegram_installation(
    installation_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    if not settings.MESSAGING_ENABLED:
        raise HTTPException(404, "Channel unavailable")
    secret = request.headers.get(TELEGRAM_SECRET_HEADER, "")
    resolved = await resolve_installation(
        db, "telegram", installation_id=installation_id, webhook_secret=secret
    )
    if resolved is None:
        raise HTTPException(403, "Invalid webhook authentication")
    batch = get_adapter("telegram").normalize(
        parse_body(await raw_body(request)), resolved.credentials, settings.MESSAGING_MAX_EVENTS
    )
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
    partitions = []
    for selected_ids in (
        [phone_ids] if installation_id else [{phone} for phone in sorted(phone_ids)]
    ):
        resolved = await resolve_installation(
            db,
            "whatsapp",
            installation_id=installation_id,
            raw=raw,
            signature=signature,
            phone_ids=selected_ids,
        )
        if resolved is None:
            raise HTTPException(403, "Invalid webhook authentication")
        partitions.append(resolved)
    if not partitions:
        raise HTTPException(400, "WhatsApp phone number id is missing")
    summary = service.IngestSummary()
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
