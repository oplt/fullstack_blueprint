import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.core.rate_limit import check_rate_limit
from backend.modules.identity.dependencies import get_current_user
from backend.modules.identity.models import User

from . import service
from .providers import (
    Provider,
    configured,
    equals,
    normalize_telegram,
    normalize_whatsapp,
    verify_whatsapp,
)
from .schemas import Channel, JobResponse, PairRequest, PairResponse, SendRequest

CHALLENGE_MAX_LENGTH = 128


def no_store(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(tags=["messaging"], dependencies=[Depends(no_store)])


async def raw_body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > 256 * 1024:
            raise HTTPException(413, "Webhook too large")
    return bytes(data)


def parse_body(raw: bytes) -> dict:
    try:
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError
        return body
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(400, "Invalid webhook") from None


@router.get("/channels", response_model=list[Channel])
async def channels(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.list_channels(db, user.id)


@router.post("/pair", response_model=PairResponse)
async def pair(
    payload: PairRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    await check_rate_limit(f"messaging:pair:{user.id}", 5, 300)
    destination = (
        settings.MESSAGING_TELEGRAM_BOT_USERNAME
        if payload.provider == "telegram"
        else settings.MESSAGING_WHATSAPP_DISPLAY_NUMBER
    )
    if not destination:
        raise HTTPException(503, "Channel destination not configured")
    token, expiry = await service.create_pair(db, user.id, payload.provider)
    return PairResponse(command=f"/link {token}", destination=destination, expires_at=expiry)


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
    return await service.queue_outbound(
        db,
        user_id=user.id,
        provider=payload.provider,
        text=payload.text,
        request_id=payload.request_id,
    )


@router.get("/messages", response_model=list[JobResponse])
async def messages(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.list_messages(db, user.id)


@router.post("/webhooks/telegram")
async def telegram(request: Request, db: AsyncSession = Depends(get_db)):
    if not configured("telegram"):
        raise HTTPException(404, "Channel unavailable")
    if not equals(
        request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""),
        settings.MESSAGING_TELEGRAM_WEBHOOK_SECRET,
    ):
        raise HTTPException(403, "Invalid webhook authentication")
    events = normalize_telegram(parse_body(await raw_body(request)))
    await service.ingest_events(db, events)
    return {"ok": True}


@router.get("/webhooks/whatsapp", response_class=PlainTextResponse)
async def whatsapp_challenge(request: Request):
    if not configured("whatsapp"):
        raise HTTPException(404, "Channel unavailable")
    query = request.query_params
    challenge = query.get("hub.challenge", "")
    if (
        query.get("hub.mode") != "subscribe"
        or not equals(query.get("hub.verify_token", ""), settings.MESSAGING_WHATSAPP_VERIFY_TOKEN)
        or not challenge.isdigit()
        or len(challenge) > CHALLENGE_MAX_LENGTH
    ):
        raise HTTPException(403, "Invalid webhook verification")
    return PlainTextResponse(challenge)


@router.post("/webhooks/whatsapp")
async def whatsapp(request: Request, db: AsyncSession = Depends(get_db)):
    if not configured("whatsapp"):
        raise HTTPException(404, "Channel unavailable")
    raw = await raw_body(request)
    if not verify_whatsapp(
        raw, request.headers.get("X-Hub-Signature-256", ""), settings.MESSAGING_WHATSAPP_APP_SECRET
    ):
        raise HTTPException(403, "Invalid webhook authentication")
    try:
        events = normalize_whatsapp(parse_body(raw), settings.MESSAGING_WHATSAPP_PHONE_ID)
    except (TypeError, AttributeError):
        raise HTTPException(400, "Invalid webhook structure") from None
    events = normalize_whatsapp(parse_body(raw), settings.MESSAGING_WHATSAPP_PHONE_ID)
    await service.ingest_events(db, events)
    return {"ok": True}
