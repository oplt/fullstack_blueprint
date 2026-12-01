"""Use-case coordination for messaging installations, links and the durable inbox."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.ai.models import AiRun
from backend.modules.identity.models import User

from .adapters import registered_providers
from .admission import (
    global_queue_has_capacity,
    installation_has_capacity,
    link_counts,
    lock_link,
    owner_has_daily_capacity,
)
from .commands import parse_command
from .diagnostics import queue_diagnostics
from .installations import (
    ResolvedInstallation,
    active_installations,
)
from .installations import installation_credentials_by_link as _link_credentials
from .metrics import messaging_events_total
from .models import (
    MessagingInbox,
    MessagingInstallation,
    MessagingJob,
    MessagingLink,
    MessagingPair,
    MessagingReceipt,
    now,
    uid,
)
from .pairing import (
    _accept_pair,
    cancel_pair,
    confirm_pair,
    create_pair,
    current_pair,
    get_pair,
    pair_status,
)
from .policies import (
    ACTIVE_LINK_STATUS,
    _audit,
    digest,
    eligible,
    ensure_external_delivery_allowed,
    external_delivery_allowed,
    window_open,
)
from .providers import (
    Incoming,
    NormalizedBatch,
    Provider,
    configured,
)
from .schemas import Channel, InstallationOption, JobResponse, MessagePage

__all__ = [
    "_link_credentials",
    "cancel_pair",
    "confirm_pair",
    "create_pair",
    "current_pair",
    "digest",
    "external_delivery_allowed",
    "get_pair",
    "pair_status",
    "queue_diagnostics",
]

MAX_CURSOR_LENGTH = 256
MAX_MESSAGE_LENGTH = 1800
MESSAGING_CLEANUP_BATCH_SIZE = 500
MAX_PAGE_SIZE = 50
DEFAULT_PAGE_SIZE = 25
TERMINAL_JOB_STATUSES = ("accepted", "failed", "uncertain", "cancelled")


def dedupe_retention_seconds() -> int:
    return max(
        settings.MESSAGING_DEDUPE_RETENTION_DAYS * 86_400,
        settings.MESSAGING_EVENT_MAX_AGE_SECONDS + settings.MESSAGING_EVENT_FUTURE_SKEW_SECONDS,
    )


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


async def list_channels(db: AsyncSession, user_id: str) -> list[Channel]:
    links = (await db.scalars(select(MessagingLink).where(MessagingLink.user_id == user_id))).all()
    by_provider = {link.provider: link for link in links}
    providers = registered_providers()
    result: list[Channel] = []
    for provider in providers:
        link = by_provider.get(provider)
        installations = await active_installations(db, provider)
        available = (
            settings.MESSAGING_ENABLED
            and (provider != "whatsapp" or settings.MESSAGING_WHATSAPP_ENABLED)
            and (bool(installations) or configured(provider))
        )
        selected = next(
            (row for row in installations if link and row.id == link.installation_id), None
        )
        result.append(
            Channel(
                binding_id=f"{link.id}:{link.binding_epoch}" if link else None,
                provider=provider,
                configured=available,
                delivery_allowed=external_delivery_allowed(),
                linked=bool(link and link.status == ACTIVE_LINK_STATUS),
                link_status=link.status if link else "unlinked",
                installation_id=link.installation_id if link else None,
                installations=[
                    InstallationOption(
                        id=row.id, label=row.label or row.remote_account_hint or row.provider
                    )
                    for row in installations
                ],
                address_hint="••••" + link.address[-4:] if link else None,
                last_inbound_at=link.last_inbound_at if link else None,
                window_open=window_open(link) if link else None,
                installation_hint=selected.remote_account_hint if selected else None,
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
        if len(cursor) > MAX_CURSOR_LENGTH:
            raise ValueError
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
        created, job_id = raw.split("|", 1)
        timestamp = datetime.fromisoformat(created)
        if timestamp.tzinfo is None or str(UUID(job_id)) != job_id:
            raise ValueError
        return timestamp, job_id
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
    installation_id: str | None = None,
    delivery_status: str | None = None,
) -> MessagePage:
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    statement = (
        select(MessagingJob)
        .join(MessagingLink, MessagingLink.id == MessagingJob.link_id)
        .where(MessagingLink.user_id == user_id)
        .order_by(MessagingJob.created_at.desc(), MessagingJob.id.desc())
        .limit(limit + 1)
    )
    if installation_id:
        statement = statement.where(MessagingJob.installation_id == installation_id)
    if delivery_status:
        statement = statement.where(MessagingJob.delivery_status == delivery_status)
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
        items=[
            JobResponse.model_validate(row).model_copy(
                update={"binding_id": f"{row.link_id}:{row.binding_epoch}"}
            )
            for row in rows
        ],
        next_cursor=encode_cursor(rows[-1]) if has_more and rows else None,
    )


async def _disable_link(db: AsyncSession, user_id: str, provider: Provider) -> None:
    links = select(MessagingLink.id).where(
        MessagingLink.user_id == user_id, MessagingLink.provider == provider
    )
    await db.execute(select(MessagingLink).where(MessagingLink.id.in_(links)).with_for_update())
    await db.execute(
        update(MessagingJob)
        .where(
            MessagingJob.link_id.in_(links),
            MessagingJob.status.in_(("pending", "generating", "ready_to_send")),
        )
        .values(
            status="cancelled",
            error="link_revoked",
            claim_token=None,
            lease_expires_at=None,
            completed_at=now(),
        )
    )
    await db.execute(
        update(MessagingLink)
        .where(MessagingLink.id.in_(links))
        .values(status="revoked", binding_epoch=MessagingLink.binding_epoch + 1)
    )


async def revoke(db: AsyncSession, user_id: str, provider: Provider):
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    await _audit(db, user_id, "messaging.link_revoked", {"provider": provider})
    await db.execute(
        delete(MessagingPair).where(
            MessagingPair.user_id == user_id, MessagingPair.provider == provider
        )
    )
    await _disable_link(db, user_id, provider)
    await db.commit()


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
            MessagingJob.installation_scope == link.installation_scope,
            MessagingJob.provider == link.provider,
            MessagingJob.event_key == key,
        )
    )
    if previous:
        if previous.link_id != link.id or previous.direction != direction or previous.text != text:
            raise IdentityConflict
        raise DuplicateEvent
    if direction == "inbound":
        if not await owner_has_daily_capacity(db, link.user_id):
            raise CapacityError
        if not await installation_has_capacity(db, link):
            raise CapacityError
        recent, pending = await link_counts(db, link.id)
        if (recent or 0) >= settings.MESSAGING_PER_LINK_RATE_LIMIT or (
            pending or 0
        ) >= settings.MESSAGING_PER_LINK_PENDING_LIMIT:
            raise CapacityError
    if not await global_queue_has_capacity(db):
        # A full deployment queue is transient. Reject the webhook so the
        # provider can replay the signed batch instead of acknowledging loss.
        raise HTTPException(503, "Messaging queue capacity reached")
    job = MessagingJob(
        id=uid(),
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        binding_epoch=link.binding_epoch,
        installation_generation=link.generation,
        recipient_address=link.address,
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
            installation_scope=resolved.scope,
            installation_id=resolved.installation_id,
            event_key=event.event_key,
            outcome=outcome,
            error_code=error_code,
            job_id=job_id,
            received_at=now(),
            processed_at=now(),
        )
        .on_conflict_do_nothing(index_elements=["installation_scope", "provider", "event_key"])
    )


async def _enqueue_inbound(
    db: AsyncSession, link: MessagingLink, event: Incoming
) -> MessagingJob | None:
    try:
        async with db.begin_nested():
            return await _enqueue(
                db,
                link,
                key="in:" + event.event_key,
                direction="inbound",
                text=event.text.strip(),
                status="pending",
            )
    except CapacityError:
        return None


async def _queue_inbound_event(
    db: AsyncSession, resolved: ResolvedInstallation, link: MessagingLink, event: Incoming
) -> IngestSummary:
    job = await _enqueue_inbound(db, link, event)
    if job is None:
        await _record_inbox(
            db, resolved=resolved, event=event, outcome="throttled", error_code="capacity_reached"
        )
        return IngestSummary(throttled=1)
    await _record_inbox(db, resolved=resolved, event=event, outcome="accepted", job_id=job.id)
    return IngestSummary(accepted=1)


def _link_matches_event(
    link: MessagingLink, resolved: ResolvedInstallation, event: Incoming
) -> bool:
    return (
        link.status == ACTIVE_LINK_STATUS
        and link.address == event.address
        and link.installation_id == resolved.installation_id
        and link.generation == resolved.generation
    )


async def _ingest_one(  # noqa: PLR0911
    db: AsyncSession, resolved: ResolvedInstallation, event: Incoming
) -> IngestSummary:
    exists = await db.scalar(
        select(MessagingInbox.id).where(
            MessagingInbox.installation_scope.in_((resolved.scope, "legacy"))
            | MessagingInbox.installation_id.in_(
                select(MessagingInstallation.id).where(
                    MessagingInstallation.account_scope == resolved.scope,
                    MessagingInstallation.error_code == "ambiguous_account_scope",
                )
            ),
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
    link = await lock_link(db, link)
    if not _link_matches_event(link, resolved, event) or not eligible(
        await db.get(User, link.user_id)
    ):
        await _record_inbox(
            db, resolved=resolved, event=event, outcome="ignored", error_code="unlinked"
        )
        return IngestSummary(ignored=1)
    if parse_command(text).name == "unlink":
        await _disable_link(db, link.user_id, event.provider)
        await _audit(db, link.user_id, "messaging.phone_unlinked", {"provider": event.provider})
        await _record_inbox(db, resolved=resolved, event=event, outcome="unlinked")
        return IngestSummary(accepted=1)
    await db.execute(
        update(MessagingLink)
        .where(MessagingLink.id == link.id, MessagingLink.last_inbound_at < event.timestamp)
        .values(last_inbound_at=min(event.timestamp, now()))
    )
    return await _queue_inbound_event(db, resolved, link, event)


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
    ensure_external_delivery_allowed()
    if resolved.provider == "whatsapp" and not settings.MESSAGING_WHATSAPP_ENABLED:
        raise HTTPException(404, "Channel unavailable")
    summary = IngestSummary(
        ignored=batch.ignored,
        invalid=batch.invalid,
        receipts=len(batch.receipts),
    )
    for event in sorted(batch.events, key=lambda item: item.address):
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
        except IntegrityError as exc:
            constraint = getattr(exc.orig, "constraint_name", None) or getattr(
                getattr(exc.orig, "__cause__", None), "constraint_name", None
            )
            if constraint not in {"uq_messaging_event", "uq_messaging_inbox_event"}:
                raise
            summary = summary.merge(IngestSummary(duplicates=1))
    if resolved.installation_id:
        from .models import MessagingInstallation  # noqa: PLC0415

        observed = await db.execute(
            update(MessagingInstallation)
            .where(
                MessagingInstallation.id == resolved.installation_id,
                MessagingInstallation.generation == resolved.generation,
                MessagingInstallation.status.in_(("active", "degraded")),
            )
            .values(last_webhook_at=now(), webhook_status="observed")
            .returning(MessagingInstallation.id)
        )
        if observed.scalar_one_or_none() is None:
            raise HTTPException(409, "Installation changed during webhook processing")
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
    async with db.begin_nested():
        await _record_inbox(
            db, resolved=resolved, event=event, outcome=outcome, error_code=error_code
        )


async def _apply_receipt(receipt: MessagingReceipt, job: MessagingJob) -> None:
    rank = {"accepted": 1, "delivered": 2, "read": 3}
    current_rank = rank.get(job.delivery_status or "", 0)
    event_time = receipt.event_at or now()
    # Ignore wildly future receipt timestamps; provider clocks are not trusted
    # beyond a bounded skew.
    if (
        not now() - timedelta(seconds=dedupe_retention_seconds())
        <= event_time
        <= now() + timedelta(seconds=settings.MESSAGING_EVENT_FUTURE_SKEW_SECONDS)
    ):
        receipt.applied_at = now()
        return
    if job.provider_message_id and receipt.status in rank:
        _reduce_success_receipt(receipt, job, event_time)
    elif receipt.status == "failed" and current_rank >= rank["delivered"]:
        job.error = "delivery_evidence_conflict"
    elif receipt.status == "failed" and job.status == "accepted":
        # Accepted is terminal for the send attempt, but delivery evidence is
        # independent and may legitimately report a later failure.
        job.delivery_status = "failed"
        job.error = "provider_delivery_failed"
    elif receipt.status == "failed" and job.status not in TERMINAL_JOB_STATUSES:
        job.status = "failed"
        job.delivery_status = "failed"
        job.error = "provider_delivery_failed"
        job.completed_at = now()
    receipt.job_id = job.id
    receipt.applied_at = now()


def _reduce_success_receipt(receipt, job, event_time):
    rank = {"accepted": 1, "delivered": 2, "read": 3}
    if rank[receipt.status] <= rank.get(job.delivery_status or "", 0):
        return
    if job.delivery_status == "failed":
        if receipt.status == "accepted":
            return
        job.error = "delivery_evidence_conflict"
    job.delivery_status = receipt.status
    if receipt.status == "accepted":
        job.provider_accepted_at = event_time
    if receipt.status in {"delivered", "read"}:
        job.delivered_at = job.delivered_at or event_time
    if receipt.status == "read":
        job.read_at = event_time


async def _apply_receipts(db: AsyncSession, resolved: ResolvedInstallation, receipts) -> None:
    if not receipts:
        return
    for receipt in sorted(receipts, key=lambda item: item.provider_message_id):
        inserted = await db.execute(
            insert(MessagingReceipt)
            .values(
                id=uid(),
                provider=receipt.provider,
                installation_scope=resolved.scope,
                installation_id=resolved.installation_id,
                provider_message_id=receipt.provider_message_id,
                status=receipt.status,
                event_at=receipt.timestamp,
                applied_at=None,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    "installation_scope",
                    "provider",
                    "provider_message_id",
                    "status",
                ]
            )
            .returning(MessagingReceipt.id)
        )
        inserted.scalar_one_or_none()
        job = await db.scalar(
            select(MessagingJob)
            .where(
                MessagingJob.installation_scope == resolved.scope,
                MessagingJob.provider == receipt.provider,
                MessagingJob.provider_message_id == receipt.provider_message_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if job is not None:
            await reconcile_receipts(db, job)


async def reconcile_receipts(db: AsyncSession, job: MessagingJob) -> None:
    """Apply receipts that arrived before the provider message ID was stored."""
    if not job.provider_message_id:
        return
    pending = (
        await db.scalars(
            select(MessagingReceipt)
            .where(
                MessagingReceipt.installation_scope == job.installation_scope,
                MessagingReceipt.provider == job.provider,
                MessagingReceipt.provider_message_id == job.provider_message_id,
                MessagingReceipt.applied_at.is_(None),
            )
            .order_by(MessagingReceipt.event_at, MessagingReceipt.id)
            .with_for_update()
        )
    ).all()
    for receipt in pending:
        await _apply_receipt(receipt, job)


async def reconcile_pending_receipts(db: AsyncSession) -> None:
    """Bounded repair for receipts committed alongside provider acceptance."""
    pending = (
        select(MessagingReceipt.id)
        .where(
            MessagingReceipt.installation_scope == MessagingJob.installation_scope,
            MessagingReceipt.provider == MessagingJob.provider,
            MessagingReceipt.provider_message_id == MessagingJob.provider_message_id,
            MessagingReceipt.applied_at.is_(None),
        )
        .exists()
    )
    jobs = await db.scalars(
        select(MessagingJob)
        .where(pending)
        .order_by(MessagingJob.id)
        .limit(100)
        .with_for_update(skip_locked=True)
    )
    for job in jobs:
        await reconcile_receipts(db, job)


async def _check_outbound_channel(
    db: AsyncSession, link: MessagingLink, provider: Provider
) -> None:
    if not settings.MESSAGING_ENABLED or (
        provider == "whatsapp" and not settings.MESSAGING_WHATSAPP_ENABLED
    ):
        raise HTTPException(503, "Channel unavailable")
    ensure_external_delivery_allowed()
    if not configured(provider) and not await active_installations(db, provider):
        raise HTTPException(503, "Channel unavailable")
    credentials = await _link_credentials(db, link)
    if credentials is None:
        raise HTTPException(409, "Channel credentials are no longer valid; re-link the account")
    if not window_open(link):
        raise HTTPException(
            409, "WhatsApp conversation window closed; message the business number first"
        )
    if not await installation_has_capacity(db, link):
        raise HTTPException(429, "Provider installation capacity reached")


async def _check_outbound_queue_capacity(db: AsyncSession, link: MessagingLink) -> None:
    if not await owner_has_daily_capacity(db, link.user_id):
        raise HTTPException(429, "Daily messaging limit reached")
    pending = await db.scalar(
        select(func.count())
        .select_from(MessagingJob)
        .where(
            MessagingJob.link_id == link.id,
            MessagingJob.status.in_(("pending", "generating", "ready_to_send", "sending")),
        )
    )
    if (pending or 0) >= settings.MESSAGING_PER_LINK_PENDING_LIMIT:
        raise HTTPException(429, "Messaging capacity reached")
    if not await global_queue_has_capacity(db):
        raise HTTPException(429, "Messaging queue capacity reached")


async def queue_outbound(
    db: AsyncSession, *, user_id: str, provider: Provider, text: str, request_id: str
):
    """Call only after authenticating the owner and approving the exact message."""
    try:
        request_id = str(UUID(request_id))
    except ValueError:
        raise HTTPException(422, "Invalid request ID") from None
    text = text.strip()
    if not 1 <= len(text) <= MAX_MESSAGE_LENGTH:
        raise HTTPException(422, "Invalid message length")
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    link = await db.scalar(
        select(MessagingLink).where(
            MessagingLink.user_id == user_id,
            MessagingLink.provider == provider,
            MessagingLink.status == ACTIVE_LINK_STATUS,
        )
    )
    if not link:
        raise HTTPException(404, "Channel not linked")
    link = await lock_link(db, link)
    if link.status != ACTIVE_LINK_STATUS:
        raise HTTPException(409, "Channel unavailable")
    if not eligible(await db.get(User, user_id)):
        raise HTTPException(403, "Account unavailable")
    key = f"out:{link.id}:{link.binding_epoch}:{request_id}"
    previous = await db.scalar(
        select(MessagingJob).where(
            MessagingJob.installation_scope == link.installation_scope,
            MessagingJob.provider == provider,
            MessagingJob.event_key == key,
        )
    )
    if previous:
        if previous.text != text:
            raise HTTPException(409, "Request ID already used for different text")
        return previous
    await _check_outbound_channel(db, link, provider)
    await _check_outbound_queue_capacity(db, link)
    job = MessagingJob(
        id=uid(),
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        binding_epoch=link.binding_epoch,
        installation_generation=link.generation,
        recipient_address=link.address,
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


async def installation_or_404(db: AsyncSession, installation_id: str):
    from .models import MessagingInstallation  # noqa: PLC0415 - avoid import cycle

    row = await db.get(MessagingInstallation, installation_id)
    if row is None:
        raise HTTPException(404, "Provider installation not found")
    return row


async def cleanup(db: AsyncSession) -> dict[str, int]:
    retention_cutoff = now() - timedelta(days=settings.MESSAGING_CONTENT_RETENTION_DAYS)
    pairs = (
        select(MessagingPair.digest)
        .where(MessagingPair.expires_at < now())
        .limit(MESSAGING_CLEANUP_BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )
    inbox = (
        select(MessagingInbox.id)
        .where(MessagingInbox.received_at < now() - timedelta(seconds=dedupe_retention_seconds()))
        .limit(MESSAGING_CLEANUP_BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )
    jobs = (
        select(MessagingJob.id)
        .where(
            MessagingJob.status.in_(TERMINAL_JOB_STATUSES),
            MessagingJob.created_at
            < now() - timedelta(days=settings.MESSAGING_CONTENT_RETENTION_DAYS),
        )
        .limit(MESSAGING_CLEANUP_BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )
    receipts = (
        select(MessagingReceipt.id)
        .where(MessagingReceipt.received_at < now() - timedelta(seconds=dedupe_retention_seconds()))
        .limit(MESSAGING_CLEANUP_BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )
    ai_runs = (
        select(AiRun.id)
        .where(
            AiRun.origin.in_(("messaging", "messaging_readiness_test")),
            AiRun.created_at < retention_cutoff,
        )
        .limit(MESSAGING_CLEANUP_BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )
    counts = {}
    for kind, model, key, query in (
        ("ai_runs", AiRun, AiRun.id, ai_runs),
        ("pairs", MessagingPair, MessagingPair.digest, pairs),
        ("inbox", MessagingInbox, MessagingInbox.id, inbox),
        ("jobs", MessagingJob, MessagingJob.id, jobs),
        ("receipts", MessagingReceipt, MessagingReceipt.id, receipts),
    ):
        result = await db.execute(delete(model).where(key.in_(query)))
        counts[kind] = int(cast(CursorResult, result).rowcount or 0)
    await db.commit()
    return counts


async def ai_readiness(db: AsyncSession, user_id: str) -> list[str]:
    from .readiness import readiness  # noqa: PLC0415

    return await readiness(db, user_id)


async def test_ai_readiness(db: AsyncSession, user: User) -> bool:
    from .readiness import test_inference  # noqa: PLC0415

    if not eligible(user):
        raise HTTPException(403, "Account unavailable")
    return await test_inference(db, user)
