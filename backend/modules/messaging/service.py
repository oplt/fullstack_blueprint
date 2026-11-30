import hashlib
import secrets
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.identity.models import User

from .models import MessagingJob, MessagingLink, MessagingPair, now, uid
from .providers import Incoming, Provider, configured
from .schemas import Channel

PAIR_TOKEN_LENGTH = 32
MESSAGES_PER_MINUTE_LIMIT = 10
PENDING_MESSAGES_LIMIT = 20
MAX_MESSAGE_LENGTH = 1800


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def eligible(user: User | None) -> bool:
    return bool(
        user and user.is_active and (user.is_verified or not settings.REQUIRE_EMAIL_VERIFICATION)
    )


def window_open(link: MessagingLink) -> bool:
    return link.provider != "whatsapp" or now() - link.last_inbound_at < timedelta(
        hours=24, minutes=-2
    )


async def list_channels(db: AsyncSession, user_id: str) -> list[Channel]:
    links = (await db.scalars(select(MessagingLink).where(MessagingLink.user_id == user_id))).all()
    by_provider = {link.provider: link for link in links}
    providers: tuple[Provider, ...] = ("telegram", "whatsapp")
    result: list[Channel] = []
    for provider in providers:
        link = by_provider.get(provider)
        result.append(
            Channel(
                provider=provider,
                configured=configured(provider),
                linked=bool(link),
                address_hint="••••" + link.address[-4:] if link else None,
                last_inbound_at=link.last_inbound_at if link else None,
            )
        )
    return result


async def list_messages(db: AsyncSession, user_id: str) -> list[MessagingJob]:
    return list(
        (
            await db.scalars(
                select(MessagingJob)
                .join(MessagingLink)
                .where(MessagingLink.user_id == user_id)
                .order_by(MessagingJob.created_at.desc(), MessagingJob.id.desc())
                .limit(50)
            )
        ).all()
    )


async def create_pair(db: AsyncSession, user_id: str, provider: Provider):
    if not configured(provider):
        raise HTTPException(503, "Channel unavailable")
    # Serialize pairing creation/revocation for the same owner.
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    existing = await db.scalar(
        select(MessagingLink.id).where(
            MessagingLink.user_id == user_id, MessagingLink.provider == provider
        )
    )
    if existing:
        raise HTTPException(409, "Disconnect the existing channel first")
    await db.execute(
        delete(MessagingPair).where(
            MessagingPair.user_id == user_id, MessagingPair.provider == provider
        )
    )
    token = secrets.token_urlsafe(24)
    expires = now() + timedelta(minutes=5)
    db.add(
        MessagingPair(digest=digest(token), user_id=user_id, provider=provider, expires_at=expires)
    )
    await db.commit()
    return token, expires


async def revoke(db: AsyncSession, user_id: str, provider: Provider):
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    await db.execute(
        delete(MessagingPair).where(
            MessagingPair.user_id == user_id, MessagingPair.provider == provider
        )
    )
    await db.execute(
        delete(MessagingLink).where(
            MessagingLink.user_id == user_id, MessagingLink.provider == provider
        )
    )
    await db.commit()


async def accept_pair(db: AsyncSession, event: Incoming, token: str):
    if len(token) != PAIR_TOKEN_LENGTH:
        return
    # Lock owner before pair, matching create_pair and revoke lock ordering.
    key = digest(token)
    owner = await db.scalar(
        select(MessagingPair.user_id).where(
            MessagingPair.digest == key, MessagingPair.provider == event.provider
        )
    )
    if not owner:
        return
    user = await db.scalar(select(User).where(User.id == owner).with_for_update())
    pair = await db.scalar(
        select(MessagingPair)
        .where(MessagingPair.digest == key, MessagingPair.provider == event.provider)
        .with_for_update()
    )
    if (
        not pair
        or not eligible(user)
        or pair.expires_at <= now()
        or event.timestamp < pair.expires_at - timedelta(minutes=5, seconds=1)
    ):
        return
    stmt = (
        insert(MessagingLink)
        .values(
            id=uid(),
            user_id=owner,
            provider=event.provider,
            address=event.address,
            created_at=now(),
            last_inbound_at=event.timestamp,
        )
        .on_conflict_do_nothing()
    )
    await db.execute(stmt)
    # Consume even on conflict; do not reveal whether an address is linked elsewhere.
    await db.delete(pair)


async def enqueue(db: AsyncSession, link: MessagingLink, key: str, direction: str, text: str):
    previous = await db.scalar(
        select(MessagingJob).where(
            MessagingJob.provider == link.provider, MessagingJob.event_key == key
        )
    )
    if previous:
        if previous.link_id != link.id or previous.direction != direction or previous.text != text:
            raise HTTPException(409, "Message identity conflict")
        return previous
    recent = await db.scalar(
        select(func.count())
        .select_from(MessagingJob)
        .where(
            MessagingJob.link_id == link.id, MessagingJob.created_at >= now() - timedelta(minutes=1)
        )
    )
    pending = await db.scalar(
        select(func.count())
        .select_from(MessagingJob)
        .where(MessagingJob.link_id == link.id, MessagingJob.status.in_(["queued", "processing"]))
    )
    if recent >= MESSAGES_PER_MINUTE_LIMIT or pending >= PENDING_MESSAGES_LIMIT:
        raise HTTPException(429, "Messaging capacity reached")
    job = MessagingJob(
        id=uid(),
        link_id=link.id,
        provider=link.provider,
        event_key=key,
        direction=direction,
        text=text,
        status="queued",
    )
    db.add(job)
    await db.flush()
    return job


async def ingest(db: AsyncSession, event: Incoming):
    # No historical replay, future timestamps, media, groups or anonymous sends.
    if not now() - timedelta(minutes=15) <= event.timestamp <= now() + timedelta(seconds=30):
        return
    text = event.text.strip()
    if not text or len(text) > MAX_MESSAGE_LENGTH:
        return
    if text.startswith("/link "):
        await accept_pair(db, event, text.removeprefix("/link ").strip())
        return
    link = await db.scalar(
        select(MessagingLink)
        .where(MessagingLink.provider == event.provider, MessagingLink.address == event.address)
        .with_for_update()
    )
    if not link or event.timestamp < link.created_at - timedelta(seconds=1):
        return
    user = await db.get(User, link.user_id)
    if not eligible(user):
        return
    link.last_inbound_at = max(link.last_inbound_at, min(event.timestamp, now()))
    key = "in:" + event.event_key
    if await db.scalar(
        select(MessagingJob.id).where(
            MessagingJob.provider == event.provider, MessagingJob.event_key == key
        )
    ):
        return
    await enqueue(db, link, key, "inbound", text)


async def ingest_events(db: AsyncSession, events: list[Incoming]) -> None:
    for event in events:
        await ingest(db, event)
    await db.commit()


async def queue_outbound(
    db: AsyncSession, *, user_id: str, provider: Provider, text: str, request_id: str
):
    """Call only after authenticating the owner and approving the exact message."""
    text = text.strip()
    if not 1 <= len(text) <= MAX_MESSAGE_LENGTH:
        raise HTTPException(422, "Invalid message length")
    if not configured(provider):
        raise HTTPException(503, "Channel unavailable")
    link = await db.scalar(
        select(MessagingLink)
        .where(MessagingLink.user_id == user_id, MessagingLink.provider == provider)
        .with_for_update()
    )
    if not link:
        raise HTTPException(404, "Channel not linked")
    if not eligible(await db.get(User, user_id)):
        raise HTTPException(403, "Account unavailable")
    # Scope the client idempotency key to a connection; never accept a phone number from the LLM.
    key = "out:" + link.id + ":" + request_id
    previous = await db.scalar(
        select(MessagingJob).where(MessagingJob.provider == provider, MessagingJob.event_key == key)
    )
    if previous:
        if previous.text != text:
            raise HTTPException(409, "Request ID already used for different text")
        return previous
    if not window_open(link):
        raise HTTPException(
            409, "WhatsApp conversation window closed; message the business number first"
        )
    job = await enqueue(db, link, key, "outbound", text)
    await db.commit()
    return job
