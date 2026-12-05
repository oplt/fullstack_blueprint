"""Use-case coordination for messaging installations, links and the durable inbox."""

from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import case, delete, func, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.ai.models import AiRun
from backend.modules.identity.models import User
from backend.modules.identity.organizations.models import OrganizationMember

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
    credential_scope,
    legacy_credentials_eligible,
)
from .installations import installation_credentials_by_link as _link_credentials
from .metrics import messaging_events_total
from .models import (
    MessagingInbox,
    MessagingInstallation,
    MessagingJob,
    MessagingLink,
    MessagingOutboundRequest,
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
    MessagingAccessDenied,
    MessagingAuthorization,
    _audit,
    assert_job_scope,
    digest,
    eligible,
    ensure_external_delivery_allowed,
    external_delivery_allowed,
    messaging_authorization,
    window_open,
)
from .providers import (
    Incoming,
    NormalizedBatch,
    Provider,
    Receipt,
    configured,
    valid_provider_message_id,
    valid_whatsapp_address,
)
from .schemas import (
    MAX_BINDING_ID_LENGTH,
    MIN_BINDING_ID_LENGTH,
    Channel,
    InstallationOption,
    JobResponse,
    MessagePage,
)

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
RECEIPT_RECONCILE_BATCH_SIZE = 100
OUTBOUND_REQUEST_RETENTION_DAYS = 365
MAX_PAGE_SIZE = 50
DEFAULT_PAGE_SIZE = 25
TERMINAL_JOB_STATUSES = ("accepted", "failed", "uncertain", "cancelled")
ACTIVE_JOB_STATUSES = ("pending", "generating", "ready_to_send", "sending")
logger = logging.getLogger(__name__)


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


class StaleInstallation(Exception):
    """The authenticated installation generation changed during processing."""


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
        installations = await active_installations(db, provider, user_id=user_id)
        provider_enabled = settings.MESSAGING_ENABLED and (
            provider != "whatsapp" or settings.MESSAGING_WHATSAPP_ENABLED
        )
        selected = next(
            (row for row in installations if link and row.id == link.installation_id), None
        )
        auth: MessagingAuthorization | None = None
        authorization_denied = False
        if link and link.status == ACTIVE_LINK_STATUS:
            try:
                auth = await messaging_authorization(db, link, user_id)
            except MessagingAccessDenied:
                authorization_denied = True

        if link and link.installation_id:
            # Explicit links are usable only through their selected installation.
            # Another accessible installation or the environment singleton must
            # never make an inaccessible link look configured.
            binding_current = bool(
                selected
                and selected.generation == link.generation
                and selected.account_scope == link.installation_scope
            )
            configured_now = bool(
                provider_enabled and selected and selected.encrypted_credentials and binding_current
            )
        elif link:
            legacy = await legacy_credentials_eligible(db, provider)
            binding_current = bool(
                provider_enabled
                and legacy
                and link.generation == settings.MESSAGING_LEGACY_GENERATION
                and link.installation_scope == credential_scope(provider, legacy)
            )
            configured_now = binding_current
        else:
            legacy = await legacy_credentials_eligible(db, provider)
            binding_current = True
            configured_now = provider_enabled and (bool(installations) or bool(legacy))

        if auth is not None:
            delivery_allowed = external_delivery_allowed(auth.policy)
        elif link and link.installation_id and not authorization_denied:
            # No authorization exception but no explicit auth either; fall back to credential check.
            delivery_allowed = provider_enabled and external_delivery_allowed()
            configured_now = bool(selected and selected.encrypted_credentials) if selected else False
        elif link and link.installation_id and authorization_denied:
            # Missing explicit installation treated as legacy; policy blocked.
            delivery_allowed = False
            configured_now = False
        else:
            # Unlinked or no installation: delivery allowed by provider feature flag only.
            delivery_allowed = provider_enabled and external_delivery_allowed()
            configured_now = provider_enabled and (bool(credentials_eligible) or (bool(selected) and bool(selected.encrypted_credentials) if selected else False) or (bool(installations)))

        # Link status: distinguish "no longer authorized/re-link required", "policy blocked",
        # "provider disabled". Default to the raw link status, then override.
        if link and link.status == ACTIVE_LINK_STATUS and not provider_enabled:
            link_status = "provider_disabled"
        elif (
            link
            and link.status == ACTIVE_LINK_STATUS
            and (not link_usable or authorization_denied)
        ):
            # No longer authorized or re-link required because the installation scope
            # or generation has drifted from what the link was originally paired with.
            link_status = "requires_repair"
        else:
            link_status = link.status if link else "unlinked"
        if link and link.status == ACTIVE_LINK_STATUS and not provider_enabled:
            link_status = "provider_disabled"
        elif (
            link
            and link.status == ACTIVE_LINK_STATUS
            and (not binding_current or authorization_denied)
        ):
            link_status = "requires_repair"

        observed_generation = selected.webhook_observed_generation if selected else None
        webhook_stale = bool(
            selected
            and observed_generation is not None
            and observed_generation != selected.generation
        )
        result.append(
            Channel(
                binding_id=f"{link.id}:{link.binding_epoch}" if link else None,
                provider=provider,
                configured=configured_now,
                delivery_allowed=delivery_allowed,
                linked=bool(link and link.status == ACTIVE_LINK_STATUS),
                link_status=link_status,
                installation_id=link.installation_id if link else None,
                installation_health=selected.health_status if selected else None,
                installation_webhook_status=selected.webhook_status if selected else None,
                installation_webhook_stale=webhook_stale,
                installation_operation_status=selected.operation_status if selected else None,
                installation_last_checked_at=selected.last_checked_at if selected else None,
                installation_last_webhook_at=selected.last_webhook_at if selected else None,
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
    org_member = (
        select(OrganizationMember.id)
        .where(
            OrganizationMember.organization_id == MessagingJob.organization_id,
            OrganizationMember.user_id == user_id,
        )
        .exists()
    )
    statement = (
        select(MessagingJob)
        .join(MessagingLink, MessagingLink.id == MessagingJob.link_id)
        .where(
            MessagingLink.user_id == user_id,
            # The immutable owner snapshot and current link owner must agree.
            # Historical rows without a snapshot retain compatibility.
            or_(
                MessagingJob.owner_user_id.is_(None),
                MessagingJob.owner_user_id == user_id,
            ),
            # Organization-restricted history is denied by default once current
            # membership is gone; rows are retained, not silently deleted.
            or_(
                MessagingJob.authorization_scope != "organization",
                MessagingJob.organization_id.is_(None),
                org_member,
            ),
        )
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


async def _enqueue(  # noqa: PLR0913
    db: AsyncSession,
    link: MessagingLink,
    *,
    key: str,
    direction: str,
    text: str,
    status: str,
    authorization: MessagingAuthorization | None = None,
) -> MessagingJob:
    if authorization is None:
        authorization = await messaging_authorization(db, link, link.user_id)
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
        owner_user_id=authorization.owner_user_id or link.user_id,
        tenant_id=authorization.tenant_id,
        organization_id=authorization.organization_id,
        project_id=authorization.project_id,
        processing_policy=authorization.policy.value,
        authorization_scope=authorization.bridge_scope,
        scope_version=authorization.version,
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
    db: AsyncSession,
    link: MessagingLink,
    event: Incoming,
    authorization: MessagingAuthorization | None = None,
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
                authorization=authorization,
            )
    except CapacityError:
        return None


async def _queue_inbound_event(
    db: AsyncSession,
    resolved: ResolvedInstallation,
    link: MessagingLink,
    event: Incoming,
    authorization: MessagingAuthorization | None = None,
) -> IngestSummary:
    job = await _enqueue_inbound(db, link, event, authorization)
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
        and link.provider == event.provider
        and link.address == event.address
        and link.installation_id == resolved.installation_id
        and link.installation_scope == resolved.scope
        and link.generation == resolved.generation
    )


def _inbox_scope_match(resolved: ResolvedInstallation):
    """Match durable inbox rows only within the verified account scope.

    ``legacy`` is a sentinel for the environment-managed singleton, not a
    wildcard. An explicit installation must never let a historical legacy row
    suppress its first event with the same provider update ID.
    """
    if resolved.installation_id is None:
        return or_(
            MessagingInbox.installation_scope == resolved.scope,
            MessagingInbox.installation_scope == "legacy",
        )
    return MessagingInbox.installation_scope == resolved.scope


async def _observe_installation(db: AsyncSession, resolved: ResolvedInstallation) -> None:
    """Recheck the authenticated generation while recording webhook evidence."""
    if not resolved.installation_id:
        return
    observed = await db.execute(
        update(MessagingInstallation)
        .where(
            MessagingInstallation.id == resolved.installation_id,
            MessagingInstallation.generation == resolved.generation,
            MessagingInstallation.status.in_(("active", "degraded")),
        )
        .values(
            last_webhook_at=now(),
            webhook_status="observed",
            webhook_observed_generation=resolved.generation,
        )
        .returning(MessagingInstallation.id)
    )
    if observed.scalar_one_or_none() is None:
        raise StaleInstallation


async def _ingest_one(  # noqa: C901, PLR0911
    db: AsyncSession, resolved: ResolvedInstallation, event: Incoming
) -> IngestSummary:
    exists = await db.scalar(
        select(MessagingInbox.id).where(
            or_(
                _inbox_scope_match(resolved),
                MessagingInbox.installation_id.in_(
                    select(MessagingInstallation.id).where(
                        MessagingInstallation.provider == resolved.provider,
                        MessagingInstallation.account_scope == resolved.scope,
                        MessagingInstallation.error_code == "ambiguous_account_scope",
                    )
                ),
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
            MessagingLink.installation_scope == resolved.scope,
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
    if parse_command(text).name in {"unlink", "stop", "optout"}:
        await _disable_link(db, link.user_id, event.provider)
        await _audit(db, link.user_id, "messaging.phone_unlinked", {"provider": event.provider})
        await _record_inbox(db, resolved=resolved, event=event, outcome="unlinked")
        return IngestSummary(accepted=1)
    try:
        authorization = await messaging_authorization(db, link, link.user_id)
    except MessagingAccessDenied as exc:
        await _record_inbox(
            db, resolved=resolved, event=event, outcome="ignored", error_code=exc.code
        )
        return IngestSummary(ignored=1)
    if not external_delivery_allowed(authorization.policy):
        await _record_inbox(
            db,
            resolved=resolved,
            event=event,
            outcome="ignored",
            error_code="processing_policy_blocked",
        )
        return IngestSummary(ignored=1)
    await db.execute(
        update(MessagingLink)
        .where(MessagingLink.id == link.id, MessagingLink.last_inbound_at < event.timestamp)
        .values(last_inbound_at=min(event.timestamp, now()))
    )
    return await _queue_inbound_event(db, resolved, link, event, authorization)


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
    # Deterministic traversal only. Each event is its own short transaction so
    # one owner's lock never spans another owner's work and a partially applied
    # batch can be replayed safely.
    for event in sorted(batch.events, key=lambda item: (item.address, item.event_key)):
        try:
            async with db.begin_nested():
                outcome = await _ingest_one(db, resolved, event)
                await _observe_installation(db, resolved)
        except DuplicateEvent:
            outcome = IngestSummary(duplicates=1)
        except CapacityError:
            outcome = IngestSummary(throttled=1)
            await _safe_inbox(db, resolved, event, "throttled", "capacity")
        except StaleInstallation:
            outcome = IngestSummary(ignored=1)
            await _safe_inbox(db, resolved, event, "ignored", "stale_installation")
        except ValueError as exc:
            outcome = IngestSummary(ignored=1)
            await _safe_inbox(db, resolved, event, "ignored", str(exc)[:64])
        except IdentityConflict:
            outcome = IngestSummary(invalid=1)
        except IntegrityError as exc:
            constraint = getattr(exc.orig, "constraint_name", None) or getattr(
                getattr(exc.orig, "__cause__", None), "constraint_name", None
            )
            if constraint not in {"uq_messaging_event", "uq_messaging_inbox_event"}:
                raise
            outcome = IngestSummary(duplicates=1)
        summary = summary.merge(outcome)
        # Commit the event, its inbox outcome and any quota side effects together.
        await db.commit()
    # Recheck the authenticated generation before persisting receipts or
    # claiming webhook observation for a stale installation snapshot.
    try:
        await _observe_installation(db, resolved)
    except StaleInstallation:
        await db.rollback()
        return IngestSummary(
            accepted=summary.accepted,
            ignored=summary.ignored + len(batch.receipts),
            invalid=summary.invalid,
            duplicates=summary.duplicates,
            throttled=summary.throttled,
            receipts=0,
        )
    await _persist_receipts(db, resolved, batch.receipts)
    await db.commit()
    await _reconcile_after_ingest(db, resolved, batch.receipts)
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
    if not _receipt_time_valid(event_time):
        # Do not apply invalid timestamp evidence; let later valid receipts
        # supersede. Do not set applied_at so the row remains unapplied and
        # can be reconciled.
        return
    if receipt.provider == "whatsapp":
        # Historical rows without a recipient are not proof. New receipts require
        # a valid recipient at ingestion; invalid/null recipients are counted as
        # invalid and skipped entirely (not coerced to null, not treated as proof).
        if not valid_whatsapp_address(receipt.recipient_address):
            # Invalid recipient: skip this receipt entirely; do not set applied_at
            # so it does not occupy a dedupe slot or suppress a later valid receipt.
            return
        # A recipient mismatch means this piece of evidence does not belong to
        # this job's delivery. Quarantine it as evidence without changing the
        # job's delivery state or marking the dedupe slot.
        if receipt.recipient_address != job.recipient_address:
            logger.warning(
                "Messaging receipt recipient mismatch for provider message %s",
                receipt.provider_message_id,
            )
            # Do not set applied_at; keep the receipt unapplied so it does not
            # block a later correct receipt for the same job. The mismatch is
            # captured in audit logs but does not alter job delivery status.
            return
    skew = timedelta(seconds=settings.MESSAGING_RECEIPT_CLOCK_SKEW_SECONDS)
    if job.provider_accepted_at and event_time < job.provider_accepted_at - skew:
        # An old/forged timestamp cannot imply evidence for a newer send.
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
    # Evidence timestamps are updated independently of the strongest status.
    # A read can arrive before delivered; the later delivered receipt must still
    # supply the earliest proven delivery timestamp.
    if receipt.status == "delivered":
        job.delivered_at = min(
            value for value in (job.delivered_at, event_time) if value is not None
        )
    if receipt.status == "read":
        job.read_at = min(value for value in (job.read_at, event_time) if value is not None)
    if receipt.status == "accepted":
        job.provider_accepted_at = min(
            value for value in (job.provider_accepted_at, event_time) if value is not None
        )
    if rank[receipt.status] <= rank.get(job.delivery_status or "", 0):
        return
    if job.delivery_status == "failed":
        if receipt.status == "accepted":
            return
        job.error = "delivery_evidence_conflict"
    job.delivery_status = receipt.status


def _receipt_identity_valid(receipt: Receipt) -> bool:
    if not valid_provider_message_id(receipt.provider_message_id):
        return False
    if receipt.status not in {"accepted", "delivered", "read", "failed"}:
        return False
    return receipt.provider != "whatsapp" or valid_whatsapp_address(receipt.recipient)


def _receipt_time_valid(event_at: datetime) -> bool:
    current = now()
    return (
        current - timedelta(seconds=dedupe_retention_seconds())
        <= event_at
        <= current + timedelta(seconds=settings.MESSAGING_EVENT_FUTURE_SKEW_SECONDS)
    )


async def _persist_receipts(
    db: AsyncSession, resolved: ResolvedInstallation, receipts: list[Receipt]
) -> None:
    if not receipts:
        return
    for receipt in sorted(receipts, key=lambda item: item.provider_message_id):
        if not _receipt_identity_valid(receipt) or not _receipt_time_valid(receipt.timestamp):
            # Invalid evidence must never occupy a dedupe row and suppress a
            # later legitimate receipt for the same provider message/status.
            continue
        statement = insert(MessagingReceipt).values(
            id=uid(),
            provider=receipt.provider,
            installation_scope=resolved.scope,
            installation_id=resolved.installation_id,
            provider_message_id=receipt.provider_message_id,
            status=receipt.status,
            recipient_address=receipt.recipient,
            event_at=receipt.timestamp,
            applied_at=None,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[
                "installation_scope",
                "provider",
                "provider_message_id",
                "status",
                "recipient_address",
            ],
            set_={
                # Same-identity duplicates keep the earliest provider evidence.
                # If that early evidence arrives after the row was applied, make
                # reconciliation run again with the corrected timestamp.
                "event_at": func.least(statement.excluded.event_at, MessagingReceipt.event_at),
                "applied_at": case(
                    (statement.excluded.event_at < MessagingReceipt.event_at, None),
                    else_=MessagingReceipt.applied_at,
                ),
            },
        )
        await db.execute(statement)


async def _reconcile_ingested_receipts(
    db: AsyncSession, resolved: ResolvedInstallation, receipts: list[Receipt]
) -> None:
    keys = {(receipt.provider, receipt.provider_message_id) for receipt in receipts}
    jobs = await db.scalars(
        select(MessagingJob)
        .where(
            MessagingJob.installation_scope == resolved.scope,
            tuple_(MessagingJob.provider, MessagingJob.provider_message_id).in_(keys),
        )
        .order_by(MessagingJob.id)
        .limit(RECEIPT_RECONCILE_BATCH_SIZE)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    for job in jobs:
        await reconcile_receipts(db, job)


async def _reconcile_after_ingest(
    db: AsyncSession, resolved: ResolvedInstallation, receipts: list[Receipt]
) -> None:
    if not receipts:
        return
    try:
        await _reconcile_ingested_receipts(db, resolved, receipts)
        await db.commit()
    except Exception as exc:
        await db.rollback()
        logger.warning("Messaging receipt reconciliation deferred (%s)", type(exc).__name__)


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
    """Bounded repair for committed receipts with a known provider message ID."""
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
        .limit(RECEIPT_RECONCILE_BATCH_SIZE)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    for job in jobs:
        await reconcile_receipts(db, job)


async def _check_outbound_channel(
    db: AsyncSession, link: MessagingLink, provider: Provider, policy
) -> None:
    if not settings.MESSAGING_ENABLED or (
        provider == "whatsapp" and not settings.MESSAGING_WHATSAPP_ENABLED
    ):
        raise HTTPException(503, "Channel unavailable")
    ensure_external_delivery_allowed(policy)
    if not configured(provider) and not await active_installations(
        db, provider, user_id=link.user_id
    ):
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


def _outbound_payload_hash(
    provider: str,
    binding_id: str,
    text: str,
    parent_job_id: str | None = None,
) -> str:
    fingerprint = {"provider": provider, "binding_id": binding_id, "text": text}
    if parent_job_id is not None:
        fingerprint.update({"action": "resend", "parent_job_id": parent_job_id})
    return digest(
        json.dumps(
            fingerprint,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
    )


def _legacy_outbound_payload_hash(provider: str, binding_id: str, text: str) -> str:
    return digest(
        json.dumps(
            {"provider": provider, "binding_id": binding_id, "text": text},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
    )


async def _previous_outbound_job(  # noqa: PLR0913 - explicit idempotency fields
    db: AsyncSession,
    *,
    user_id: str,
    request_id: str,
    provider: str,
    binding_id: str,
    text: str,
    parent_job_id: str | None,
) -> MessagingJob | None:
    previous_request = await db.get(MessagingOutboundRequest, (user_id, request_id))
    if previous_request is None:
        return None
    previous_job = await db.scalar(
        select(MessagingJob)
        .join(MessagingLink, MessagingLink.id == MessagingJob.link_id)
        .where(
            MessagingJob.id == previous_request.job_id,
            MessagingJob.direction == "outbound",
            MessagingLink.user_id == user_id,
        )
    )
    if previous_job is None:
        # The ledger deliberately survives content cleanup. Never create a new
        # target when the retained child can no longer be authenticated.
        raise HTTPException(409, "Original message is no longer available")
    if (previous_job.parent_job_id or None) != (parent_job_id or None):
        raise HTTPException(409, "Request ID already used for a different action")
    expected = _outbound_payload_hash(provider, binding_id, text, parent_job_id)
    allowed = {expected}
    if parent_job_id is not None:
        # Historical resend entries predate v2 fingerprints and used the plain
        # send hash. The parent/action check above disambiguates that legacy row.
        allowed.add(_legacy_outbound_payload_hash(provider, binding_id, text))
    if previous_request.payload_hash not in allowed:
        raise HTTPException(409, "Request ID already used for a different message")
    return previous_job


async def queue_outbound(  # noqa: C901, PLR0913
    db: AsyncSession,
    *,
    user_id: str,
    provider: Provider,
    text: str,
    request_id: str,
    binding_id: str,
    parent_job_id: str | None = None,
):
    """Call only after authenticating the owner and approving the exact message."""
    try:
        request_id = str(UUID(request_id))
    except ValueError:
        raise HTTPException(422, "Invalid request ID") from None
    text = text.strip()
    if not 1 <= len(text) <= MAX_MESSAGE_LENGTH:
        raise HTTPException(422, "Invalid message length")
    if not isinstance(binding_id, str) or not (
        MIN_BINDING_ID_LENGTH <= len(binding_id) <= MAX_BINDING_ID_LENGTH
    ):
        raise HTTPException(422, "Invalid phone binding")
    user = await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise HTTPException(403, "Account unavailable")
    payload_hash = _outbound_payload_hash(provider, binding_id, text, parent_job_id)
    previous_job = await _previous_outbound_job(
        db,
        user_id=user_id,
        request_id=request_id,
        provider=provider,
        binding_id=binding_id,
        text=text,
        parent_job_id=parent_job_id,
    )
    if previous_job is not None:
        return previous_job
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
    if f"{link.id}:{link.binding_epoch}" != binding_id:
        raise HTTPException(409, "Phone connection changed; review the destination again")
    if not eligible(user):
        raise HTTPException(403, "Account unavailable")
    try:
        authorization = await messaging_authorization(db, link, user_id)
    except MessagingAccessDenied as exc:
        raise HTTPException(403, exc.code) from None
    if not external_delivery_allowed(authorization.policy):
        raise HTTPException(
            403,
            "External messaging delivery is blocked by the active processing policy",
        )
    key = f"out:{link.id}:{link.binding_epoch}:{request_id}"
    await _check_outbound_channel(db, link, provider, authorization.policy)
    await _check_outbound_queue_capacity(db, link)
    job = MessagingJob(
        id=uid(),
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        binding_epoch=link.binding_epoch,
        installation_generation=link.generation,
        recipient_address=link.address,
        parent_job_id=parent_job_id,
        owner_user_id=authorization.owner_user_id or user_id,
        tenant_id=authorization.tenant_id,
        organization_id=authorization.organization_id,
        project_id=authorization.project_id,
        processing_policy=authorization.policy.value,
        authorization_scope=authorization.bridge_scope,
        scope_version=authorization.version,
        provider=provider,
        event_key=key,
        direction="outbound",
        text=text,
        status="ready_to_send",
        next_attempt_at=now(),
    )
    db.add(job)
    db.add(
        MessagingOutboundRequest(
            owner_user_id=user_id,
            request_id=request_id,
            payload_hash=payload_hash,
            job_id=job.id,
            expires_at=now() + timedelta(days=OUTBOUND_REQUEST_RETENTION_DAYS),
        )
    )
    await _audit(
        db,
        user_id,
        "messaging.message_queued",
        {
            "provider": provider,
            "direction": "outbound",
            "job_id": job.id,
            "parent_job_id": parent_job_id,
        },
    )
    await db.commit()
    return job


async def resend_message(  # noqa: C901, PLR0912 - explicit idempotency/authorization chain
    db: AsyncSession,
    *,
    user_id: str,
    job_id: str,
    request_id: str,
    binding_id: str,
    acknowledge_duplicate: bool,
) -> MessagingJob:
    if not settings.MESSAGING_RESEND_ENABLED:
        raise HTTPException(403, "Manual resend is not enabled")
    if not acknowledge_duplicate:
        raise HTTPException(409, "Acknowledge that resend may create a duplicate")
    try:
        request_id = str(UUID(request_id))
    except ValueError:
        raise HTTPException(422, "Invalid request ID") from None
    original = await db.scalar(
        select(MessagingJob)
        .join(MessagingLink, MessagingLink.id == MessagingJob.link_id)
        .where(
            MessagingJob.id == job_id,
            MessagingLink.user_id == user_id,
            or_(
                MessagingJob.owner_user_id.is_(None),
                MessagingJob.owner_user_id == user_id,
            ),
        )
    )
    if original is None:
        # A retained ledger row means this was already accepted. After the
        # parent/job content is gone, fail closed instead of creating a target.
        if await db.get(MessagingOutboundRequest, (user_id, request_id)) is not None:
            raise HTTPException(409, "Original message is no longer available")
        raise HTTPException(404, "Message not found")
    # Resolve an exact prior retry before mutable parent state, link generation
    # or policy/window checks can turn an idempotent retry into a rejection.
    previous = await _previous_outbound_job(
        db,
        user_id=user_id,
        request_id=request_id,
        provider=original.provider,
        binding_id=binding_id,
        text=original.text,
        parent_job_id=original.id,
    )
    if previous is not None:
        return previous
    if original.direction != "outbound" or original.status not in {"uncertain", "failed"}:
        raise HTTPException(409, "Only an uncertain or failed outbound message may be resent")
    link = await db.scalar(
        select(MessagingLink).where(
            MessagingLink.user_id == user_id,
            MessagingLink.provider == original.provider,
            MessagingLink.status == ACTIVE_LINK_STATUS,
        )
    )
    if link is None:
        raise HTTPException(409, "The original phone is no longer linked")
    link = await lock_link(db, link)
    if (
        link.id != original.link_id
        or link.binding_epoch != original.binding_epoch
        or link.generation != original.installation_generation
        or link.installation_scope != original.installation_scope
        or link.installation_id != original.installation_id
        or link.address != original.recipient_address
    ):
        raise HTTPException(409, "Original phone binding or installation changed")
    refreshed_user = await db.scalar(
        select(User).where(User.id == user_id).execution_options(populate_existing=True)
    )
    if refreshed_user is None or not eligible(refreshed_user):
        raise HTTPException(403, "Account unavailable")
    try:
        authorization = await messaging_authorization(db, link, user_id)
    except MessagingAccessDenied as exc:
        raise HTTPException(403, exc.code) from None
    if not external_delivery_allowed(authorization.policy) or not window_open(link):
        raise HTTPException(409, "Resend is not allowed by current policy or window")
    try:
        assert_job_scope(original, authorization)
    except MessagingAccessDenied as exc:
        raise HTTPException(403, exc.code) from None
    return await queue_outbound(
        db,
        user_id=user_id,
        provider=original.provider,  # type: ignore[arg-type]
        text=original.text,
        request_id=request_id,
        binding_id=binding_id,
        parent_job_id=original.id,
    )


async def cancel_message(db: AsyncSession, *, user_id: str, job_id: str) -> MessagingJob:
    if not settings.MESSAGING_CANCEL_ENABLED:
        raise HTTPException(403, "Message cancellation is not enabled")
    job = await db.scalar(
        select(MessagingJob)
        .join(MessagingLink, MessagingLink.id == MessagingJob.link_id)
        .where(
            MessagingJob.id == job_id,
            MessagingLink.user_id == user_id,
            or_(
                MessagingJob.owner_user_id.is_(None),
                MessagingJob.owner_user_id == user_id,
            ),
        )
    )
    if job is None:
        raise HTTPException(404, "Message not found")
    if job.status == "sending":
        raise HTTPException(
            409, "Delivery may already be in progress and cannot be cancelled safely"
        )
    if job.status not in {"pending", "generating", "ready_to_send"}:
        raise HTTPException(409, "Message is no longer cancellable")
    changed = await db.execute(
        update(MessagingJob)
        .where(
            MessagingJob.id == job_id,
            MessagingJob.status.in_(("pending", "generating", "ready_to_send")),
        )
        .values(
            status="cancelled",
            error="cancelled_by_owner",
            completed_at=now(),
            claim_token=None,
            lease_expires_at=None,
            send_token=None,
        )
        .returning(MessagingJob.id)
    )
    if changed.scalar_one_or_none() is None:
        await db.rollback()
        raise HTTPException(409, "Message changed before it could be cancelled")
    await _audit(db, user_id, "messaging.message_cancelled", {"job_id": job_id})
    await db.commit()
    return await db.get(MessagingJob, job_id, populate_existing=True)


async def installation_or_404(db: AsyncSession, installation_id: str):
    from .models import MessagingInstallation  # noqa: PLC0415 - avoid import cycle

    row = await db.get(MessagingInstallation, installation_id)
    if row is None:
        raise HTTPException(404, "Provider installation not found")
    return row


async def cleanup(db: AsyncSession) -> dict[str, int]:
    retention_cutoff = now() - timedelta(days=settings.MESSAGING_CONTENT_RETENTION_DAYS)
    dedupe_cutoff = now() - timedelta(seconds=dedupe_retention_seconds())
    pairs = (
        select(MessagingPair.digest)
        .where(MessagingPair.expires_at < now())
        .order_by(MessagingPair.expires_at, MessagingPair.digest)
        .limit(MESSAGING_CLEANUP_BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )
    inbox = (
        select(MessagingInbox.id)
        .where(MessagingInbox.received_at < dedupe_cutoff)
        .order_by(MessagingInbox.received_at, MessagingInbox.id)
        .limit(MESSAGING_CLEANUP_BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )
    jobs = (
        select(MessagingJob.id)
        .where(
            MessagingJob.status.in_(TERMINAL_JOB_STATUSES),
            MessagingJob.created_at < retention_cutoff,
        )
        .order_by(MessagingJob.created_at, MessagingJob.id)
        .limit(MESSAGING_CLEANUP_BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )
    receipts = (
        select(MessagingReceipt.id)
        .where(MessagingReceipt.received_at < dedupe_cutoff)
        .order_by(MessagingReceipt.received_at, MessagingReceipt.id)
        .limit(MESSAGING_CLEANUP_BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )
    outbound_requests = (
        select(MessagingOutboundRequest.owner_user_id, MessagingOutboundRequest.request_id)
        .where(MessagingOutboundRequest.expires_at < now())
        .order_by(
            MessagingOutboundRequest.expires_at,
            MessagingOutboundRequest.owner_user_id,
            MessagingOutboundRequest.request_id,
        )
        .limit(MESSAGING_CLEANUP_BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )
    active_run_reference = (
        select(MessagingJob.id)
        .where(
            MessagingJob.ai_run_id == AiRun.id,
            MessagingJob.status.in_(ACTIVE_JOB_STATUSES),
        )
        .exists()
    )
    ai_runs = (
        select(AiRun.id)
        .where(
            AiRun.origin.in_(("messaging", "messaging_readiness_test")),
            AiRun.created_at < retention_cutoff,
            ~active_run_reference,
        )
        .order_by(AiRun.created_at, AiRun.id)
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
    expired_requests = await db.execute(
        delete(MessagingOutboundRequest).where(
            tuple_(MessagingOutboundRequest.owner_user_id, MessagingOutboundRequest.request_id).in_(
                outbound_requests
            ),
            MessagingOutboundRequest.expires_at < now(),
        )
    )
    counts["outbound_requests"] = int(cast(CursorResult, expired_requests).rowcount or 0)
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
