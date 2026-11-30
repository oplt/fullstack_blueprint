"""Use-case coordination for messaging installations, links and the durable inbox."""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.processing_policy import ProcessingPolicy, allows_cloud_text, resolve_policy
from backend.modules.identity.models import User
from backend.modules.integrations.service import IntegrationRegistry

from .installations import (
    ResolvedInstallation,
    active_installations,
    credential_cipher,
    env_credentials,
    installation_credentials,
)
from .metrics import messaging_events_total
from .models import (
    MessagingInbox,
    MessagingJob,
    MessagingLink,
    MessagingPair,
    MessagingReceipt,
    now,
    uid,
)
from .providers import (
    Incoming,
    NormalizedBatch,
    Provider,
    ProviderCredentials,
    configured,
    credentials_configured,
)
from .schemas import Channel, MessagePage

PAIR_TOKEN_LENGTH = 32
MAX_MESSAGE_LENGTH = 1800
MAX_PAGE_SIZE = 50
DEFAULT_PAGE_SIZE = 25
ACTIVE_LINK_STATUS = "active"
TERMINAL_JOB_STATUSES = ("accepted", "failed", "uncertain", "cancelled")


class CapacityError(Exception):
    """A single event was throttled; siblings in the same batch still proceed."""


class DuplicateEvent(Exception):
    """Provider retry that has already been recorded."""


class IdentityConflict(Exception):
    """The same idempotency key was reused for a different message."""


@dataclass(frozen=True, slots=True)
class IngestSummary:
    accepted: int = 0
    ignored: int = 0
    invalid: int = 0
    duplicates: int = 0
    throttled: int = 0
    receipts: int = 0

    def merge(self, other: IngestSummary) -> IngestSummary:
        return IngestSummary(
            accepted=self.accepted + other.accepted,
            ignored=self.ignored + other.ignored,
            invalid=self.invalid + other.invalid,
            duplicates=self.duplicates + other.duplicates,
            throttled=self.throttled + other.throttled,
            receipts=self.receipts + other.receipts,
        )

    def as_dict(self) -> dict[str, int]:
        return {
            "accepted": self.accepted,
            "ignored": self.ignored,
            "invalid": self.invalid,
            "duplicates": self.duplicates,
            "throttled": self.throttled,
            "receipts": self.receipts,
        }


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def _audit(db: AsyncSession, user_id: str | None, action: str, metadata: dict) -> None:
    await IntegrationRegistry(db, credential_cipher()).audit(
        user_id or "deployment", None, user_id, action, metadata
    )


def eligible(user: User | None) -> bool:
    return bool(
        user and user.is_active and (user.is_verified or not settings.REQUIRE_EMAIL_VERIFICATION)
    )


def window_open(link: MessagingLink) -> bool:
    if link.provider != "whatsapp":
        return True
    grace = timedelta(minutes=settings.MESSAGING_WHATSAPP_SESSION_GRACE_MINUTES)
    window = timedelta(hours=settings.MESSAGING_WHATSAPP_SESSION_HOURS)
    return now() - link.last_inbound_at < window - grace


def external_delivery_allowed() -> bool:
    policy = resolve_policy()
    if policy is ProcessingPolicy.LOCAL_ONLY:
        return False
    return allows_cloud_text(policy)


def ensure_external_delivery_allowed() -> None:
    if not external_delivery_allowed():
        raise HTTPException(
            403,
            "External messaging delivery is blocked by the active processing policy",
        )


async def list_channels(db: AsyncSession, user_id: str) -> list[Channel]:
    links = (
        await db.scalars(
            select(MessagingLink).where(
                MessagingLink.user_id == user_id, MessagingLink.status == ACTIVE_LINK_STATUS
            )
        )
    ).all()
    by_provider = {link.provider: link for link in links}
    providers: tuple[Provider, ...] = ("telegram", "whatsapp")
    result: list[Channel] = []
    for provider in providers:
        link = by_provider.get(provider)
        installations = await active_installations(db, provider)
        available = bool(installations) or configured(provider)
        result.append(
            Channel(
                provider=provider,
                configured=available,
                linked=bool(link),
                address_hint="••••" + link.address[-4:] if link else None,
                last_inbound_at=link.last_inbound_at if link else None,
                window_open=window_open(link) if link else None,
                installation_hint=installations[0].remote_account_hint if installations else None,
            )
        )
    return result


def encode_cursor(job: MessagingJob) -> str:
    raw = f"{job.created_at.isoformat()}|{job.id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> tuple[datetime, str] | None:
    if not cursor:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
        created, job_id = raw.split("|", 1)
        return datetime.fromisoformat(created), job_id
    except (ValueError, UnicodeError, TypeError):
        raise HTTPException(422, "Invalid message cursor") from None


async def list_messages(  # noqa: PLR0913
    db: AsyncSession,
    user_id: str,
    *,
    limit: int = DEFAULT_PAGE_SIZE,
    cursor: str | None = None,
    provider: Provider | None = None,
    direction: str | None = None,
    status: str | None = None,
) -> MessagePage:
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    statement = (
        select(MessagingJob)
        .join(MessagingLink, MessagingLink.id == MessagingJob.link_id)
        .where(MessagingLink.user_id == user_id)
        .order_by(MessagingJob.created_at.desc(), MessagingJob.id.desc())
        .limit(limit + 1)
    )
    if provider:
        statement = statement.where(MessagingJob.provider == provider)
    if direction:
        statement = statement.where(MessagingJob.direction == direction)
    if status:
        statement = statement.where(MessagingJob.status == status)
    decoded = decode_cursor(cursor)
    if decoded:
        created_at, job_id = decoded
        statement = statement.where(
            (MessagingJob.created_at < created_at)
            | ((MessagingJob.created_at == created_at) & (MessagingJob.id < job_id))
        )
    rows = list((await db.scalars(statement)).all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    return MessagePage(
        items=rows,
        next_cursor=encode_cursor(rows[-1]) if has_more and rows else None,
    )


async def create_pair(db: AsyncSession, user_id: str, provider: Provider):
    if not configured(provider) and not await active_installations(db, provider):
        raise HTTPException(503, "Channel unavailable")
    ensure_external_delivery_allowed()
    # Serialize pairing creation/revocation for the same owner.
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    existing = await db.scalar(
        select(MessagingLink.id).where(
            MessagingLink.user_id == user_id,
            MessagingLink.provider == provider,
            MessagingLink.status == ACTIVE_LINK_STATUS,
        )
    )
    if existing:
        raise HTTPException(409, "Disconnect the existing channel first")
    await db.execute(
        delete(MessagingLink).where(
            MessagingLink.user_id == user_id,
            MessagingLink.provider == provider,
            MessagingLink.status != ACTIVE_LINK_STATUS,
        )
    )
    installations = await active_installations(db, provider)
    installation = installations[0] if installations else None
    if installation is None:
        credentials = env_credentials(provider)
        destination = (
            credentials.telegram_bot_username
            if provider == "telegram"
            else credentials.whatsapp_display_number
        )
    else:
        destination = installation.remote_account_hint
    if not destination:
        raise HTTPException(503, "Channel destination not configured")
    await db.execute(
        delete(MessagingPair).where(
            MessagingPair.user_id == user_id, MessagingPair.provider == provider
        )
    )
    token = secrets.token_urlsafe(24)
    expires = now() + timedelta(seconds=settings.MESSAGING_PAIR_TTL_SECONDS)
    pair = MessagingPair(
        digest=digest(token),
        user_id=user_id,
        provider=provider,
        installation_id=installation.id if installation else None,
        status="pending",
        expires_at=expires,
    )
    db.add(pair)
    await _audit(db, user_id, "messaging.pair_requested", {"provider": provider})
    await db.commit()
    return token, expires, pair.digest, destination


async def get_pair(db: AsyncSession, user_id: str, pair_id: str) -> MessagingPair:
    pair = await db.scalar(
        select(MessagingPair).where(
            MessagingPair.digest == pair_id, MessagingPair.user_id == user_id
        )
    )
    if pair is None:
        raise HTTPException(404, "Pairing request not found")
    return pair


async def pair_status(db: AsyncSession, user_id: str, pair_id: str) -> MessagingPair:
    pair = await get_pair(db, user_id, pair_id)
    if pair.status == "pending" and pair.expires_at <= now():
        pair.status = "expired"
        await db.commit()
    return pair


async def cancel_pair(db: AsyncSession, user_id: str, pair_id: str) -> None:
    pair = await get_pair(db, user_id, pair_id)
    pair.status = "cancelled"
    pair.consumed_at = now()
    await _audit(db, user_id, "messaging.pair_cancelled", {"provider": pair.provider})
    await db.commit()


async def confirm_pair(db: AsyncSession, user_id: str, pair_id: str) -> MessagingLink:
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    pair = await db.scalar(
        select(MessagingPair)
        .where(MessagingPair.digest == pair_id, MessagingPair.user_id == user_id)
        .with_for_update()
    )
    if pair is None:
        raise HTTPException(404, "Pairing request not found")
    if pair.status == "consumed":
        raise HTTPException(409, "Pairing request was already used")
    if pair.status != "pending_confirmation":
        raise HTTPException(409, "Pairing request is not ready for confirmation")
    if pair.expires_at <= now():
        pair.status = "expired"
        await db.commit()
        raise HTTPException(410, "Pairing request expired")
    user = await db.get(User, user_id)
    if not eligible(user) or not pair.remote_address:
        raise HTTPException(403, "Account is not eligible for pairing")
    generation = 0
    if pair.installation_id:
        from .models import MessagingInstallation  # noqa: PLC0415 - avoid import cycle

        installation = await db.get(MessagingInstallation, pair.installation_id)
        if installation is None or installation.status not in {"active", "degraded"}:
            raise HTTPException(409, "Provider installation is no longer available")
        generation = installation.generation
    created = now()
    link = MessagingLink(
        id=uid(),
        user_id=user_id,
        installation_id=pair.installation_id,
        provider=pair.provider,
        address=pair.remote_address,
        status=ACTIVE_LINK_STATUS,
        generation=generation,
        created_at=created,
        last_inbound_at=created,
    )
    try:
        async with db.begin_nested():
            await db.execute(
                insert(MessagingLink).values(
                    id=link.id,
                    user_id=link.user_id,
                    installation_id=link.installation_id,
                    provider=link.provider,
                    address=link.address,
                    status=link.status,
                    generation=link.generation,
                    created_at=link.created_at,
                    last_inbound_at=link.last_inbound_at,
                )
            )
    except IntegrityError:
        pair.status = "consumed"
        pair.consumed_at = now()
        await db.commit()
        raise HTTPException(409, "This provider account is already linked") from None
    pair.status = "consumed"
    pair.consumed_at = now()
    await _audit(db, user_id, "messaging.pair_confirmed", {"provider": pair.provider})
    await db.commit()
    return link


async def revoke(db: AsyncSession, user_id: str, provider: Provider):
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    await _audit(db, user_id, "messaging.link_revoked", {"provider": provider})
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


async def _accept_pair(
    db: AsyncSession, resolved: ResolvedInstallation, event: Incoming, token: str
) -> None:
    if len(token) != PAIR_TOKEN_LENGTH:
        raise ValueError("invalid pairing token")
    key = digest(token)
    owner = await db.scalar(
        select(MessagingPair.user_id).where(
            MessagingPair.digest == key, MessagingPair.provider == event.provider
        )
    )
    if not owner:
        raise ValueError("unknown pairing token")
    await db.execute(select(User.id).where(User.id == owner).with_for_update())
    pair = await db.scalar(
        select(MessagingPair)
        .where(MessagingPair.digest == key, MessagingPair.provider == event.provider)
        .with_for_update()
    )
    if pair is None or pair.installation_id != resolved.installation_id:
        raise ValueError("unknown pairing token")
    user = await db.get(User, owner)
    if (
        not eligible(user)
        or pair.expires_at <= now()
        or event.timestamp < pair.expires_at - timedelta(hours=1)
    ):
        raise ValueError("expired pairing token")
    if pair.status == "pending_confirmation":
        if pair.remote_address != event.address:
            raise ValueError("pairing conflict")
        return
    if pair.status != "pending":
        raise ValueError("unusable pairing token")
    pair.status = "pending_confirmation"
    pair.remote_address = event.address
    pair.remote_name = event.remote_name
    pair.expires_at = now() + timedelta(seconds=settings.MESSAGING_PAIR_TTL_SECONDS)


def _is_connection_error(exc: BaseException) -> bool:
    return isinstance(exc, DBAPIError) and not isinstance(exc, IntegrityError)


async def _enqueue(
    db: AsyncSession,
    link: MessagingLink,
    *,
    key: str,
    direction: str,
    text: str,
    status: str,
) -> MessagingJob:
    previous = await db.scalar(
        select(MessagingJob).where(
            MessagingJob.provider == link.provider, MessagingJob.event_key == key
        )
    )
    if previous:
        if previous.link_id != link.id or previous.direction != direction or previous.text != text:
            raise IdentityConflict
        raise DuplicateEvent
    if direction == "inbound":
        recent = await db.scalar(
            select(func.count())
            .select_from(MessagingJob)
            .where(
                MessagingJob.link_id == link.id,
                MessagingJob.direction == "inbound",
                MessagingJob.created_at >= now() - timedelta(minutes=1),
            )
        )
        pending = await db.scalar(
            select(func.count())
            .select_from(MessagingJob)
            .where(
                MessagingJob.link_id == link.id,
                MessagingJob.status.in_(("pending", "generating", "ready_to_send", "sending")),
            )
        )
        if (
            recent >= settings.MESSAGING_PER_LINK_RATE_LIMIT
            or pending >= settings.MESSAGING_PER_LINK_PENDING_LIMIT
        ):
            raise CapacityError
    job = MessagingJob(
        id=uid(),
        link_id=link.id,
        installation_id=link.installation_id,
        provider=link.provider,
        event_key=key,
        direction=direction,
        text=text,
        status=status,
        next_attempt_at=now(),
    )
    db.add(job)
    await db.flush()
    return job


async def _record_inbox(
    db: AsyncSession,
    *,
    resolved: ResolvedInstallation,
    event: Incoming,
    outcome: str,
    error_code: str | None = None,
    job_id: str | None = None,
) -> None:
    await db.execute(
        insert(MessagingInbox)
        .values(
            id=uid(),
            provider=resolved.provider,
            installation_id=resolved.installation_id,
            event_key=event.event_key,
            outcome=outcome,
            error_code=error_code,
            job_id=job_id,
            received_at=now(),
            processed_at=now(),
        )
        .on_conflict_do_nothing(index_elements=["provider", "event_key"])
    )


async def _ingest_one(  # noqa: PLR0911
    db: AsyncSession, resolved: ResolvedInstallation, event: Incoming
) -> IngestSummary:
    exists = await db.scalar(
        select(MessagingInbox.id).where(
            MessagingInbox.provider == resolved.provider,
            MessagingInbox.event_key == event.event_key,
        )
    )
    if exists:
        raise DuplicateEvent
    if not _event_within_window(event):
        await _record_inbox(
            db, resolved=resolved, event=event, outcome="ignored", error_code="stale_event"
        )
        return IngestSummary(ignored=1)
    text = event.text.strip()
    if not text:
        await _record_inbox(
            db, resolved=resolved, event=event, outcome="ignored", error_code="empty_message"
        )
        return IngestSummary(ignored=1)
    if len(text) > MAX_MESSAGE_LENGTH:
        await _record_inbox(
            db, resolved=resolved, event=event, outcome="ignored", error_code="message_too_long"
        )
        return IngestSummary(ignored=1)
    link_token = _pair_token(text)
    if link_token is not None:
        await _accept_pair(db, resolved, event, link_token)
        await _record_inbox(db, resolved=resolved, event=event, outcome="pair_proof")
        return IngestSummary(accepted=1)
    link = await db.scalar(
        select(MessagingLink).where(
            MessagingLink.provider == event.provider,
            MessagingLink.address == event.address,
            MessagingLink.status == ACTIVE_LINK_STATUS,
            MessagingLink.installation_id.is_(None)
            if resolved.installation_id is None
            else MessagingLink.installation_id == resolved.installation_id,
        )
    )
    if not link or not eligible(await db.get(User, link.user_id)):
        await _record_inbox(
            db, resolved=resolved, event=event, outcome="ignored", error_code="unlinked"
        )
        return IngestSummary(ignored=1)
    if resolved.installation_id and link.generation != resolved.generation:
        await _record_inbox(
            db, resolved=resolved, event=event, outcome="ignored", error_code="stale_link"
        )
        return IngestSummary(ignored=1)
    await db.execute(
        update(MessagingLink)
        .where(MessagingLink.id == link.id, MessagingLink.last_inbound_at < event.timestamp)
        .values(last_inbound_at=min(event.timestamp, now()))
    )
    job = await _enqueue(
        db,
        link,
        key="in:" + event.event_key,
        direction="inbound",
        text=text,
        status="pending",
    )
    await _record_inbox(db, resolved=resolved, event=event, outcome="accepted", job_id=job.id)
    return IngestSummary(accepted=1)


def _event_within_window(event: Incoming) -> bool:
    current = now()
    return (
        current - timedelta(seconds=settings.MESSAGING_EVENT_MAX_AGE_SECONDS)
        <= event.timestamp
        <= current + timedelta(seconds=settings.MESSAGING_EVENT_FUTURE_SKEW_SECONDS)
    )


def _pair_token(text: str) -> str | None:
    for prefix in ("/link ", "/start "):
        if text.startswith(prefix):
            return text.removeprefix(prefix).strip()
    return None


async def ingest_events(  # noqa: C901
    db: AsyncSession, resolved: ResolvedInstallation, batch: NormalizedBatch
) -> IngestSummary:
    summary = IngestSummary(
        ignored=batch.ignored,
        invalid=batch.invalid,
        receipts=len(batch.receipts),
    )
    for event in batch.events:
        try:
            async with db.begin_nested():
                summary = summary.merge(await _ingest_one(db, resolved, event))
        except DuplicateEvent:
            summary = summary.merge(IngestSummary(duplicates=1))
        except CapacityError:
            summary = summary.merge(IngestSummary(throttled=1))
            await _safe_inbox(db, resolved, event, "throttled", "capacity")
        except ValueError as exc:
            summary = summary.merge(IngestSummary(ignored=1))
            await _safe_inbox(db, resolved, event, "ignored", str(exc)[:64])
        except IdentityConflict:
            summary = summary.merge(IngestSummary(invalid=1))
        except IntegrityError:
            summary = summary.merge(IngestSummary(duplicates=1))
        except DBAPIError as exc:
            if _is_connection_error(exc):
                raise
            summary = summary.merge(IngestSummary(invalid=1))
    await _apply_receipts(db, resolved, batch.receipts)
    await db.commit()
    for outcome, count in summary.as_dict().items():
        if count:
            messaging_events_total.labels(outcome=outcome).inc(count)
    return summary


async def _safe_inbox(
    db: AsyncSession,
    resolved: ResolvedInstallation,
    event: Incoming,
    outcome: str,
    error_code: str | None,
) -> None:
    try:
        async with db.begin_nested():
            await _record_inbox(
                db, resolved=resolved, event=event, outcome=outcome, error_code=error_code
            )
    except DBAPIError:
        return


async def _apply_receipts(db: AsyncSession, resolved: ResolvedInstallation, receipts) -> None:
    if not receipts:
        return
    for receipt in receipts:
        inserted = await db.execute(
            insert(MessagingReceipt)
            .values(
                id=uid(),
                provider=receipt.provider,
                installation_id=resolved.installation_id,
                provider_message_id=receipt.provider_message_id,
                status=receipt.status,
                event_at=receipt.timestamp,
            )
            .on_conflict_do_nothing(index_elements=["provider", "provider_message_id", "status"])
            .returning(MessagingReceipt.id)
        )
        if inserted.scalar_one_or_none() is None:
            continue
        job = await db.scalar(
            select(MessagingJob).where(
                MessagingJob.provider == receipt.provider,
                MessagingJob.provider_message_id == receipt.provider_message_id,
            )
        )
        if job is None:
            continue
        rank = {"accepted": 1, "delivered": 2, "read": 3}
        current_rank = rank.get(job.delivery_status or "", 0)
        if receipt.status in rank and rank[receipt.status] >= current_rank:
            job.delivery_status = receipt.status
            if receipt.status in {"delivered", "read"}:
                job.delivered_at = receipt.timestamp
        elif receipt.status == "failed" and job.status not in TERMINAL_JOB_STATUSES:
            job.status = "failed"
            job.error = "provider_delivery_failed"
            job.completed_at = now()


async def queue_outbound(  # noqa: C901
    db: AsyncSession, *, user_id: str, provider: Provider, text: str, request_id: str
):
    """Call only after authenticating the owner and approving the exact message."""
    ensure_external_delivery_allowed()
    text = text.strip()
    if not 1 <= len(text) <= MAX_MESSAGE_LENGTH:
        raise HTTPException(422, "Invalid message length")
    if not configured(provider) and not await active_installations(db, provider):
        raise HTTPException(503, "Channel unavailable")
    link = await db.scalar(
        select(MessagingLink)
        .where(
            MessagingLink.user_id == user_id,
            MessagingLink.provider == provider,
            MessagingLink.status == ACTIVE_LINK_STATUS,
        )
        .with_for_update()
    )
    if not link:
        raise HTTPException(404, "Channel not linked")
    if not eligible(await db.get(User, user_id)):
        raise HTTPException(403, "Account unavailable")
    credentials = await _link_credentials(db, link)
    if credentials is None:
        raise HTTPException(409, "Channel credentials are no longer valid; re-link the account")
    if not window_open(link):
        raise HTTPException(
            409, "WhatsApp conversation window closed; message the business number first"
        )
    key = "out:" + link.id + ":" + request_id
    previous = await db.scalar(
        select(MessagingJob).where(MessagingJob.provider == provider, MessagingJob.event_key == key)
    )
    if previous:
        if previous.text != text:
            raise HTTPException(409, "Request ID already used for different text")
        return previous
    today = await db.scalar(
        select(func.count())
        .select_from(MessagingJob)
        .join(MessagingLink)
        .where(
            MessagingLink.user_id == user_id,
            MessagingJob.direction == "outbound",
            MessagingJob.created_at >= now() - timedelta(days=1),
        )
    )
    if today >= settings.MESSAGING_PER_OWNER_DAILY_LIMIT:
        raise HTTPException(429, "Daily outbound message limit reached")
    pending = await db.scalar(
        select(func.count())
        .select_from(MessagingJob)
        .where(
            MessagingJob.link_id == link.id,
            MessagingJob.status.in_(("pending", "generating", "ready_to_send", "sending")),
        )
    )
    if pending >= settings.MESSAGING_PER_LINK_PENDING_LIMIT:
        raise HTTPException(429, "Messaging capacity reached")
    job = MessagingJob(
        id=uid(),
        link_id=link.id,
        installation_id=link.installation_id,
        provider=provider,
        event_key=key,
        direction="outbound",
        text=text,
        status="ready_to_send",
        next_attempt_at=now(),
    )
    db.add(job)
    await _audit(
        db,
        user_id,
        "messaging.message_queued",
        {"provider": provider, "direction": "outbound", "job_id": job.id},
    )
    await db.commit()
    return job


async def _link_credentials(db: AsyncSession, link: MessagingLink) -> ProviderCredentials | None:
    if link.installation_id:
        from .models import MessagingInstallation  # noqa: PLC0415 - avoid import cycle

        installation = await db.get(MessagingInstallation, link.installation_id)
        if installation is None or installation.status not in {"active", "degraded"}:
            return None
        if installation.generation != link.generation:
            return None
        credentials = installation_credentials(installation)
    else:
        credentials = env_credentials(link.provider)  # type: ignore[arg-type]
    return credentials if credentials_configured(link.provider, credentials) else None  # type: ignore[arg-type]


async def installation_or_404(db: AsyncSession, installation_id: str):
    from .models import MessagingInstallation  # noqa: PLC0415 - avoid import cycle

    row = await db.get(MessagingInstallation, installation_id)
    if row is None:
        raise HTTPException(404, "Provider installation not found")
    return row


async def cleanup(db: AsyncSession) -> dict[str, int]:
    pairs = await db.execute(
        delete(MessagingPair).where(
            MessagingPair.expires_at
            < now() - timedelta(seconds=settings.MESSAGING_PAIR_TTL_SECONDS)
        )
    )
    inbox = await db.execute(
        delete(MessagingInbox).where(
            MessagingInbox.received_at
            < now() - timedelta(days=settings.MESSAGING_DEDUPE_RETENTION_DAYS)
        )
    )
    content = await db.execute(
        delete(MessagingJob).where(
            MessagingJob.status.in_(TERMINAL_JOB_STATUSES),
            MessagingJob.created_at
            < now() - timedelta(days=settings.MESSAGING_CONTENT_RETENTION_DAYS),
        )
    )
    await db.commit()
    return {
        "pairs": int(pairs.rowcount or 0),
        "inbox": int(inbox.rowcount or 0),
        "jobs": int(content.rowcount or 0),
    }
