import json
import logging
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.core.rate_limit import check_rate_limit
from backend.modules.identity.dependencies import get_current_user
from backend.modules.identity.models import User

from . import service
from .installations import (
    ResolvedInstallation,
    create_installation,
    list_installations,
    resolve_installation,
    revoke_installation,
    rotate_installation,
    test_installation,
)
from .models import MessagingInstallation
from .providers import (
    NormalizedBatch,
    Provider,
    ProviderCredentials,
    configured,
    equals,
    normalize_telegram_batch,
    normalize_whatsapp_batch,
)
from .schemas import (
    Channel,
    IngestionResult,
    InstallationCreate,
    InstallationRotate,
    InstallationTestResult,
    InstallationView,
    JobResponse,
    MessagePage,
    MessagingHealth,
    PairRequest,
    PairResponse,
    PairView,
    SendRequest,
)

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
        last_checked_at=row.last_checked_at,
        created_at=row.created_at,
        error_code=row.error_code,
    )


@router.get("/channels", response_model=list[Channel])
async def channels(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.list_channels(db, user.id)


@router.post("/pair", response_model=PairResponse)
async def pair(
    payload: PairRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    await check_rate_limit(f"messaging:pair:{user.id}", 5, 300)
    token, expiry, pair_id, destination = await service.create_pair(db, user.id, payload.provider)
    return PairResponse(
        pair_id=pair_id, command=f"/link {token}", destination=destination, expires_at=expiry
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
        status=pair.status,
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
        request_id=payload.request_id,
    )


@router.get("/messages", response_model=MessagePage)
async def messages(  # noqa: PLR0913, PLR0917
    limit: int = 25,
    cursor: str | None = None,
    provider: Provider | None = None,
    direction: str | None = None,
    status: str | None = None,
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
    )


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
    if payload.provider == "whatsapp" and not credentials.whatsapp_verify_token:
        credentials = _replace_verify_token(credentials, secrets.token_urlsafe(32))
    if payload.provider == "telegram" and not credentials.telegram_webhook_secret:
        credentials = _replace_telegram_secret(credentials, secrets.token_urlsafe(32))
    row = await create_installation(
        db,
        provider=payload.provider,
        credentials=credentials,
        label=payload.label,
        owner_user_id=admin.id,
    )
    return installation_view(row)


@router.post("/installations/{installation_id}/test", response_model=InstallationTestResult)
async def test_installation_route(
    installation_id: str,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(admin_user),
):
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
    _admin: User = Depends(admin_user),
):
    row = await service.installation_or_404(db, installation_id)
    await rotate_installation(db, row, payload.to_credentials())
    return installation_view(row)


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
    db: AsyncSession = Depends(get_db), _user: User = Depends(get_current_user)
):
    rows = await list_installations(db)
    active = [row for row in rows if row.status in {"active", "degraded"}]
    reasons: list[str] = []
    if not settings.MESSAGING_ENABLED:
        reasons.append("messaging_disabled")
    if not settings.AI_ENABLED:
        reasons.append("ai_disabled")
    if not settings.AI_COMPATIBLE_BASE_URL:
        reasons.append("local_ai_endpoint_missing")
    if not active and not any(configured(provider) for provider in ("telegram", "whatsapp")):
        reasons.append("provider_not_configured")
    return MessagingHealth(
        enabled=settings.MESSAGING_ENABLED,
        worker_healthy=await _worker_healthy(),
        installations=len(active),
        degraded_reasons=reasons,
    )


async def _worker_healthy() -> bool:
    try:
        from backend.core.cache import get_redis_client  # noqa: PLC0415

        async for _key in get_redis_client().scan_iter(match="ga:messaging:worker:health:*"):
            return True
    except Exception:
        return False
    return False


def _hint(address: str | None) -> str | None:
    return "••••" + address[-4:] if address else None


def _replace_verify_token(credentials: ProviderCredentials, token: str) -> ProviderCredentials:
    return ProviderCredentials(
        telegram_token=credentials.telegram_token,
        telegram_webhook_secret=credentials.telegram_webhook_secret,
        telegram_bot_username=credentials.telegram_bot_username,
        whatsapp_token=credentials.whatsapp_token,
        whatsapp_phone_id=credentials.whatsapp_phone_id,
        whatsapp_app_secret=credentials.whatsapp_app_secret,
        whatsapp_verify_token=token,
        whatsapp_graph_version=credentials.whatsapp_graph_version,
        whatsapp_display_number=credentials.whatsapp_display_number,
    )


def _replace_telegram_secret(credentials: ProviderCredentials, token: str) -> ProviderCredentials:
    return ProviderCredentials(
        telegram_token=credentials.telegram_token,
        telegram_webhook_secret=token,
        telegram_bot_username=credentials.telegram_bot_username,
        whatsapp_token=credentials.whatsapp_token,
        whatsapp_phone_id=credentials.whatsapp_phone_id,
        whatsapp_app_secret=credentials.whatsapp_app_secret,
        whatsapp_verify_token=credentials.whatsapp_verify_token,
        whatsapp_graph_version=credentials.whatsapp_graph_version,
        whatsapp_display_number=credentials.whatsapp_display_number,
    )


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
    batch = normalize_telegram_batch(
        parse_body(await raw_body(request)), max_events=settings.MESSAGING_MAX_EVENTS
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
    batch = normalize_telegram_batch(
        parse_body(await raw_body(request)), max_events=settings.MESSAGING_MAX_EVENTS
    )
    return await _ingest(db, resolved, batch)


async def _whatsapp_challenge(
    request: Request, db: AsyncSession, installation_id: str | None
) -> PlainTextResponse:
    if not settings.MESSAGING_ENABLED:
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
    if not settings.MESSAGING_ENABLED:
        raise HTTPException(404, "Channel unavailable")
    raw = await raw_body(request)
    payload = parse_body(raw)
    phone_ids = _whatsapp_phone_ids(payload)
    signature = request.headers.get(WHATSAPP_SIGNATURE_HEADER, "")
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
    if not resolved.phone_id:
        raise HTTPException(400, "WhatsApp phone number id is not configured")
    batch = normalize_whatsapp_batch(
        payload,
        resolved.phone_id,
        max_events=settings.MESSAGING_MAX_EVENTS,
    )
    return await _ingest(db, resolved, batch)


def _whatsapp_phone_ids(payload: dict) -> set[str]:
    ids: set[str] = set()
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes") or []:
            value = change.get("value") if isinstance(change, dict) else None
            metadata = value.get("metadata") if isinstance(value, dict) else None
            phone_id = metadata.get("phone_number_id") if isinstance(metadata, dict) else None
            if isinstance(phone_id, str) and phone_id:
                ids.add(phone_id)
    return ids


@router.post("/webhooks/whatsapp", response_model=IngestionResult)
async def whatsapp(request: Request, db: AsyncSession = Depends(get_db)):
    return await _whatsapp_ingest(request, db, None)


@router.post("/webhooks/whatsapp/{installation_id}", response_model=IngestionResult)
async def whatsapp_installation(
    installation_id: str, request: Request, db: AsyncSession = Depends(get_db)
):
    return await _whatsapp_ingest(request, db, installation_id)
