"""Bounded, crash-safe PostgreSQL queue worker for messaging.

State machine::

    pending -> generating -> ready_to_send -> sending -> accepted
                          \\-> failed / cancelled / uncertain

Database transactions are short and never span provider or LLM I/O. A claim
token fences every transition. A job that may already have reached a provider
is never automatically resent.
"""

import asyncio
import json
import logging
import os
import secrets
import socket
from dataclasses import dataclass
from datetime import timedelta
from http import HTTPStatus
from time import perf_counter

import httpx
from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import aliased

from backend.core.config import settings
from backend.core.db.session import SessionLocal, engine
from backend.core.processing_policy import (
    PolicyViolation,
    endpoint_is_local,
    ensure_text_allowed,
)
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.ai.runs import AiRunService
from backend.modules.identity.models import User
from backend.modules.integrations.service import IntegrationRegistry
from backend.modules.platform.service import PlatformConfigService

from .adapters import get_adapter
from .admission import lock_link
from .commands import help_lines, parse_command
from .installations import credential_cipher, installation_credentials_by_link
from .metrics import (
    messaging_cleanup_total,
    messaging_delivery_latency_ms,
    messaging_failures_total,
    messaging_inference_latency_ms,
    messaging_oldest_pending_seconds,
    messaging_oldest_ready_seconds,
    messaging_queue_claims_total,
    messaging_queue_depth,
    messaging_queue_wait_ms,
    messaging_receipt_lag_seconds,
    messaging_uncertain_total,
    messaging_worker_heartbeat_total,
)
from .models import MessagingJob, MessagingLink, MessagingReceipt, now, uid
from .policies import MessagingAccessDenied, job_policy, messaging_authorization
from .providers import DeliveryError, ProviderCredentials
from .readiness import messaging_prompt, prompt_valid
from .send_limits import (
    SendGateScope,
    admit_send,
    classify_delivery_failure,
    record_send_result,
)
from .service import (
    MESSAGING_CLEANUP_BATCH_SIZE,
    eligible,
    external_delivery_allowed,
    reconcile_pending_receipts,
    reconcile_receipts,
    window_open,
)
from .service import (
    cleanup as cleanup_content,
)

logger = logging.getLogger(__name__)

ACTIVE_QUEUE_STATUSES = ("pending", "generating", "ready_to_send", "sending")
MAX_REPLY_LENGTH = 1800
SHORTENED_REPLY_LENGTH = 1760
DELIVERY_LEASE_MARGIN_SECONDS = 30
HEARTBEAT_TTL_SECONDS = 60
DEFAULT_RETRY_AFTER_SECONDS = 5
RECOVERY_BATCH_SIZE = 100
CLEANUP_MAX_BATCHES = 20
ACCEPTANCE_PERSIST_ATTEMPTS = 3
ACCEPTANCE_PERSIST_DELAYS = (0.0, 0.05, 0.15)
WORKER_INSTANCE = f"{socket.gethostname()}:{os.getpid()}:{uid()}"
WORKER_PROGRESS: dict[str, float | None] = {
    "claim_at": None,
    "recovery_at": None,
    "cleanup_at": None,
}


@dataclass(frozen=True, slots=True)
class SendScope:
    """Credential-free identity used for the shared provider send gate."""

    provider: str
    installation_scope: str
    recipient_address: str | None = None


@dataclass(frozen=True, slots=True)
class DeliveryContext:
    """Immutable snapshot committed immediately before provider I/O.

    Once this context exists the job is ``sending`` and has a durable
    ``send_token``. A crash from here on is resolved by the send-token fencing
    rules, never by retrying the provider call from a new claim.
    """

    job_id: str
    token: str
    provider: str
    address: str
    body: str
    credentials: ProviderCredentials


def _before_deadline():
    return MessagingJob.deadline_at > func.clock_timestamp()


def _live_lease():
    return MessagingJob.lease_expires_at > func.clock_timestamp()


def backoff_seconds(attempt: int, retry_after_seconds: int | None = None) -> int:
    exponent = max(0, min(attempt - 1, 10))
    base = settings.MESSAGING_RETRY_BASE_SECONDS * (2**exponent)
    local = min(base, settings.MESSAGING_RETRY_MAX_SECONDS)
    local += secrets.randbelow(max(1, local // 5 + 1))
    local = min(local, settings.MESSAGING_RETRY_MAX_SECONDS)
    # A provider Retry-After is a floor, never truncated by local backoff.
    return max(local, retry_after_seconds or 0)


def _help_reply() -> str:
    return (
        "Available commands:\n"
        + "\n".join(help_lines())
        + "\nPlain messages are treated as questions."
        + "\nFor opt-out use /stop or /unlink confirm. Contact the operator for human help."
    )


def _status_reply(link: MessagingLink, job: MessagingJob) -> str:
    return (
        f"Provider: {link.provider}\n"
        f"Link: active\n"
        f"Last inbound: {link.last_inbound_at.isoformat()}\n"
        f"Current request: {job.status}\n"
        f"Attempts: {job.attempt_count}"
    )


def _command(text: str) -> tuple[str | None, str]:
    parsed = parse_command(text)
    return (
        (parsed.name, parsed.argument)
        if parsed.name in {"help", "status", "ask"}
        else (
            "unknown",
            "",
        )
    )


def shorten_reply(reply: str) -> str:
    if len(reply) <= MAX_REPLY_LENGTH:
        return reply
    return reply[:SHORTENED_REPLY_LENGTH] + "\n[Response shortened]"


def _classify_ai_failure(exc: HTTPException) -> tuple[str, bool]:
    cause = exc.__cause__
    if isinstance(cause, AiProviderError):
        permanent = {
            AiErrorKind.AUTHENTICATION: "ai_authentication_failed",
            AiErrorKind.CONFIGURATION: "ai_configuration_invalid",
            AiErrorKind.INVALID_REQUEST: "ai_request_invalid",
            AiErrorKind.BUDGET_EXCEEDED: "ai_budget_exceeded",
        }
        if cause.kind in permanent:
            return permanent[cause.kind], False
        if cause.kind == AiErrorKind.TIMEOUT:
            return "ai_timeout", True
        transient = cause.kind in {
            AiErrorKind.RATE_LIMIT,
            AiErrorKind.TRANSIENT,
            AiErrorKind.CIRCUIT_OPEN,
        }
        return "ai_execution_failed", transient or cause.retryable
    if exc.status_code == HTTPStatus.GATEWAY_TIMEOUT:
        return "ai_timeout", True
    return "ai_execution_failed", exc.status_code in {
        HTTPStatus.TOO_MANY_REQUESTS,
        HTTPStatus.BAD_GATEWAY,
        HTTPStatus.SERVICE_UNAVAILABLE,
    }


async def _audit_transaction(
    db,
    job_id: str,
    action: str,
    code: str | None = None,
    *,
    provider: str | None = None,
    installation_id: str | None = None,
) -> None:
    """Write critical audit evidence in the same transaction as the state change."""
    job = await db.get(MessagingJob, job_id)
    owner = job.owner_user_id if job else None
    if job is not None and owner is None:
        link = await db.get(MessagingLink, job.link_id)
        owner = link.user_id if link else None
    await IntegrationRegistry(db, credential_cipher()).audit(
        owner or "deployment",
        None,
        owner,
        action,
        {
            "job_id": job_id,
            "provider": provider or (job.provider if job else None),
            "installation_id": installation_id or (job.installation_id if job else None),
            "error_code": code,
        },
    )


async def _recover_expired(db) -> None:
    current = func.clock_timestamp()
    await _recover_batch(
        db,
        (
            MessagingJob.status.in_(("pending", "ready_to_send")),
            MessagingJob.deadline_at <= current,
            (
                MessagingJob.claim_token.is_(None)
                | MessagingJob.lease_expires_at.is_(None)
                | (MessagingJob.lease_expires_at <= current)
            ),
        ),
        status="failed",
        error="queue_age_exceeded",
        completed_at=current,
        claim_token=None,
        lease_expires_at=None,
    )
    await _recover_batch(
        db,
        (
            MessagingJob.status == "sending",
            MessagingJob.lease_expires_at.is_not(None),
            MessagingJob.lease_expires_at < current,
        ),
        status="uncertain",
        error="delivery_unconfirmed",
        delivery_status="uncertain",
        completed_at=current,
        claim_token=None,
        lease_expires_at=None,
    )
    # A completed AI run whose worker crashed before recording ready_to_send can
    # be advanced without generating again.
    await _recover_batch(
        db,
        (
            MessagingJob.status == "generating",
            MessagingJob.lease_expires_at.is_not(None),
            MessagingJob.lease_expires_at < current,
            MessagingJob.deadline_at > current,
            MessagingJob.ai_run_id.is_not(None),
            MessagingJob.reply.is_not(None),
        ),
        status="ready_to_send",
        ai_run_phase="completed",
        claim_token=None,
        lease_expires_at=None,
        next_attempt_at=current,
    )
    await _recover_batch(
        db,
        (
            MessagingJob.status.in_(("pending", "generating")),
            MessagingJob.generation_attempt_count >= settings.MESSAGING_MAX_ATTEMPTS,
            MessagingJob.lease_expires_at.is_(None) | (MessagingJob.lease_expires_at < current),
        ),
        status="failed",
        error="attempts_exhausted",
        completed_at=current,
        claim_token=None,
        lease_expires_at=None,
    )
    await _recover_batch(
        db,
        (
            MessagingJob.status == "ready_to_send",
            MessagingJob.delivery_attempt_count >= settings.MESSAGING_MAX_DELIVERY_ATTEMPTS,
            MessagingJob.lease_expires_at.is_(None) | (MessagingJob.lease_expires_at < current),
        ),
        status="failed",
        error="attempts_exhausted",
        completed_at=current,
        claim_token=None,
        lease_expires_at=None,
    )
    # Expired generation work that has already exhausted the deadline fails
    # without being advanced to another queue cycle.
    await _recover_batch(
        db,
        (
            MessagingJob.status == "generating",
            MessagingJob.deadline_at <= current,
            MessagingJob.lease_expires_at.is_(None) | (MessagingJob.lease_expires_at < current),
        ),
        status="failed",
        error="queue_age_exceeded",
        completed_at=current,
        claim_token=None,
        lease_expires_at=None,
    )
    await _recover_batch(
        db,
        (
            MessagingJob.status == "generating",
            MessagingJob.lease_expires_at.is_not(None),
            MessagingJob.lease_expires_at < current,
            MessagingJob.deadline_at > current,
        ),
        status="pending",
        claim_token=None,
        lease_expires_at=None,
        next_attempt_at=current,
    )
    await _recover_batch(
        db,
        (
            MessagingJob.status.in_(("pending", "ready_to_send")),
            MessagingJob.lease_expires_at < current,
        ),
        claim_token=None,
        lease_expires_at=None,
    )
    await db.commit()


async def _recover_batch(db, conditions: tuple, **values) -> None:
    candidates = (
        select(MessagingJob.id)
        .where(*conditions)
        .order_by(MessagingJob.created_at, MessagingJob.id)
        .limit(RECOVERY_BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )
    # The locking subquery atomically selects at most one bounded batch. Its
    # FOR UPDATE lock prevents a concurrent worker from changing a candidate
    # (for example renewing a lease) before this update commits.
    await db.execute(
        update(MessagingJob)
        .where(MessagingJob.id.in_(candidates))
        .values(
            **values,
        )
    )


async def claim() -> tuple[str, str] | None:
    async with SessionLocal() as db:
        current = func.clock_timestamp()
        earlier = aliased(MessagingJob)
        earlier_exists = (
            select(earlier.id)
            .where(
                earlier.link_id == MessagingJob.link_id,
                earlier.id != MessagingJob.id,
                earlier.status.in_(ACTIVE_QUEUE_STATUSES),
                (earlier.created_at < MessagingJob.created_at)
                | (
                    (earlier.created_at == MessagingJob.created_at) & (earlier.id < MessagingJob.id)
                ),
            )
            .exists()
        )
        claimable = (
            MessagingJob.status.in_(("pending", "ready_to_send"))
            & MessagingJob.claim_token.is_(None)
            & MessagingJob.lease_expires_at.is_(None)
        )
        stage_budget = or_(
            and_(
                MessagingJob.status == "pending",
                MessagingJob.generation_attempt_count < settings.MESSAGING_MAX_ATTEMPTS,
            ),
            and_(
                MessagingJob.status == "ready_to_send",
                MessagingJob.delivery_attempt_count < settings.MESSAGING_MAX_DELIVERY_ATTEMPTS,
            ),
        )
        job = await db.scalar(
            select(MessagingJob)
            .where(
                claimable,
                stage_budget,
                MessagingJob.next_attempt_at <= current,
                _before_deadline(),
                ~earlier_exists,
            )
            .order_by(MessagingJob.created_at, MessagingJob.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            await db.commit()
            WORKER_PROGRESS["claim_at"] = now().timestamp()
            return None
        token = str(uid())
        values = {
            "status": "generating" if job.status == "pending" else "ready_to_send",
            "claim_token": token,
            "lease_expires_at": func.clock_timestamp()
            + timedelta(seconds=settings.MESSAGING_LEASE_SECONDS),
            "attempt_count": MessagingJob.attempt_count + 1,
            "started_at": func.clock_timestamp(),
        }
        if job.status == "pending":
            values["generation_attempt_count"] = MessagingJob.generation_attempt_count + 1
        else:
            values["delivery_attempt_count"] = MessagingJob.delivery_attempt_count + 1
        claimed = await db.execute(
            update(MessagingJob)
            .where(
                MessagingJob.id == job.id,
                claimable,
                stage_budget,
                MessagingJob.next_attempt_at <= func.clock_timestamp(),
                _before_deadline(),
            )
            .values(**values)
            .returning(MessagingJob.id)
        )
        if claimed.scalar_one_or_none() is None:
            await db.rollback()
            return None
        job_id = job.id
        queue_wait_ms = max(0.0, (now() - job.created_at).total_seconds() * 1000)
        await db.commit()
        messaging_queue_wait_ms.observe(queue_wait_ms)
        WORKER_PROGRESS["claim_at"] = now().timestamp()
        messaging_queue_claims_total.inc()
        return job_id, token


async def _load_claim(
    db, job_id: str, token: str, expected: tuple[str, ...]
) -> tuple[MessagingJob, MessagingLink, User] | None:
    """Load and validate a claim without decrypting provider credentials."""
    job = await db.scalar(
        select(MessagingJob)
        .where(
            MessagingJob.id == job_id,
            MessagingJob.claim_token == token,
            MessagingJob.status.in_(expected),
            _live_lease(),
            _before_deadline(),
        )
        .execution_options(populate_existing=True)
    )
    if job is None:
        return None
    link = await db.get(MessagingLink, job.link_id)
    user = await db.get(User, link.user_id) if link else None
    if (
        link is None
        or user is None
        or link.status != "active"
        or job.provider != link.provider
        or job.installation_scope != link.installation_scope
        or job.installation_id != link.installation_id
        or job.binding_epoch != link.binding_epoch
        or job.installation_generation != link.generation
        or job.recipient_address != link.address
    ):
        return None
    if link.provider == "whatsapp" and not settings.MESSAGING_WHATSAPP_ENABLED:
        return None
    return job, link, user


async def _load_claimed(
    db, job_id: str, token: str, expected: tuple[str, ...]
) -> tuple[MessagingJob, MessagingLink, User, ProviderCredentials] | None:
    loaded = await _load_claim(db, job_id, token, expected)
    if loaded is None:
        return None
    job, link, user = loaded
    credentials = await installation_credentials_by_link(db, link)
    if credentials is None:
        return None
    return job, link, user, credentials


async def _load_gate_scope(job_id: str, token: str) -> SendScope | None:
    """Derive the gate identity in a short transaction before provider budget."""
    async with SessionLocal() as db:
        loaded = await _load_claim(db, job_id, token, ("ready_to_send",))
        if loaded is None:
            return None
        job, _link, _user = loaded
        return SendScope(
            provider=job.provider,
            installation_scope=job.installation_scope,
            recipient_address=job.recipient_address,
        )


async def _transition_claim(db, job_id: str, token: str, states: tuple[str, ...], **values) -> bool:
    changed = await db.execute(
        update(MessagingJob)
        .where(
            MessagingJob.id == job_id,
            MessagingJob.claim_token == token,
            MessagingJob.status.in_(states),
            _live_lease(),
            _before_deadline(),
        )
        .values(**values)
        .returning(MessagingJob.id)
    )
    return changed.scalar_one_or_none() is not None


async def _fail_orphan(job_id: str, token: str, code: str) -> None:
    async with SessionLocal() as db:
        changed = await _transition_claim(
            db,
            job_id,
            token,
            ("generating", "ready_to_send"),
            status="failed",
            error=code,
            completed_at=func.clock_timestamp(),
            claim_token=None,
            lease_expires_at=None,
        )
        if changed:
            await db.commit()
        else:
            await db.rollback()


async def _fail_generation(job_id: str, token: str, code: str, *, retryable: bool) -> None:
    async with SessionLocal() as db:
        row = (
            await db.execute(
                select(MessagingJob, func.clock_timestamp())
                .where(
                    MessagingJob.id == job_id,
                    MessagingJob.claim_token == token,
                    MessagingJob.status == "generating",
                    _live_lease(),
                    _before_deadline(),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if row is None:
            await db.rollback()
            return
        job, current_time = row
        delay = backoff_seconds(job.generation_attempt_count)
        remaining = (job.deadline_at - current_time).total_seconds()
        retry_within_deadline = (
            retryable
            and job.generation_attempt_count < settings.MESSAGING_MAX_ATTEMPTS
            and delay < remaining
        )
        if retry_within_deadline:
            changed = await _transition_claim(
                db,
                job_id,
                token,
                ("generating",),
                status="pending",
                error=code,
                next_attempt_at=func.clock_timestamp() + timedelta(seconds=delay),
                claim_token=None,
                lease_expires_at=None,
            )
        else:
            if retryable and delay >= remaining:
                code = "retry_after_exceeds_queue_age"
            changed = await _transition_claim(
                db,
                job_id,
                token,
                ("generating",),
                status="failed",
                error=code,
                completed_at=func.clock_timestamp(),
                claim_token=None,
                lease_expires_at=None,
            )
        if not changed:
            await db.rollback()
            return
        await _audit_transaction(db, job_id, "messaging.generation_failed", code)
        await db.commit()
        messaging_failures_total.labels(stage="generation").inc()


async def _resume_generation(db, job: MessagingJob, user_id: str, token: str) -> bool | None:  # noqa: PLR0911 - explicit run-state exits
    """Reuse a completed correlated AI run; never repeat an ambiguous run."""
    if not job.ai_run_id:
        return None
    run = await AiRunService(db).repo.get_run_for_user(user_id, job.ai_run_id)
    if run is None:
        if job.ai_run_phase in {None, "reserved"}:
            # No durable run row exists. The provider call happens only after
            # the running row is committed, so this is proven pre-I/O and safe
            # to retry with the same reserved run id.
            return None
        await db.rollback()
        await _fail_generation(job.id, token, "ai_generation_uncertain", retryable=False)
        return False
    origin = getattr(run, "origin", "messaging")
    run_version_id = getattr(run, "prompt_version_id", job.prompt_version_id)
    if origin != "messaging" or (
        job.prompt_version_id and run_version_id and run_version_id != job.prompt_version_id
    ):
        await db.rollback()
        await _fail_generation(job.id, token, "ai_run_mismatch", retryable=False)
        return False
    if run.status in {"failed", "cancelled"}:
        changed = await _transition_claim(
            db,
            job.id,
            token,
            ("generating",),
            ai_run_id=None,
            ai_run_phase=None,
        )
        if changed:
            await db.commit()
            return None
        await db.rollback()
        return False
    if run.status != "completed":
        await db.rollback()
        await _fail_generation(job.id, token, "ai_generation_uncertain", retryable=False)
        return False
    reply = shorten_reply((run.output_text or "").strip())
    if not reply:
        await db.rollback()
        await _fail_generation(job.id, token, "empty_ai_response", retryable=False)
        return False
    changed = await _transition_claim(
        db,
        job.id,
        token,
        ("generating",),
        reply=reply,
        status="ready_to_send",
        ai_run_phase="completed",
        prompt_version_id=run_version_id or job.prompt_version_id,
        lease_expires_at=func.clock_timestamp()
        + timedelta(seconds=settings.MESSAGING_LEASE_SECONDS),
        error=None,
    )
    if not changed:
        await db.rollback()
        return False
    await db.commit()
    return True


async def _mark_ready(db, job_id: str, token: str, reply: str | None = None) -> bool:
    values = {
        "status": "ready_to_send",
        "lease_expires_at": func.clock_timestamp()
        + timedelta(seconds=settings.MESSAGING_LEASE_SECONDS),
    }
    if reply is not None:
        values["reply"] = reply
    changed = await _transition_claim(db, job_id, token, ("generating",), **values)
    if not changed:
        await db.rollback()
        return False
    await db.commit()
    return True


async def generate(job_id: str, token: str) -> bool:  # noqa: C901, PLR0911, PLR0912, PLR0915
    try:
        async with SessionLocal() as db:
            loaded = await _load_claimed(db, job_id, token, ("generating", "ready_to_send"))
            if loaded is None:
                await db.rollback()
                await _fail_orphan(job_id, token, "channel_unavailable")
                return False
            job, link, user, _credentials = loaded
            if not eligible(user) or not window_open(link) or not settings.MESSAGING_ENABLED:
                await db.rollback()
                await _fail_generation(job_id, token, "channel_unavailable", retryable=False)
                return False
            try:
                authorization = await messaging_authorization(db, link, user.id)
            except MessagingAccessDenied as exc:
                await db.rollback()
                await _fail_generation(job_id, token, exc.code, retryable=False)
                return False
            policy = job_policy(authorization, job.processing_policy)
            if not external_delivery_allowed(policy):
                await db.rollback()
                await _fail_generation(job_id, token, "processing_policy_blocked", retryable=False)
                return False
            if job.status == "ready_to_send":
                return True
            if job.direction == "outbound":
                return await _mark_ready(db, job_id, token)
            command, text = _command(job.text)
            if command == "unknown" or (command == "ask" and not text):
                command = "help"
            if command == "help":
                return await _mark_ready(db, job_id, token, _help_reply())
            if command == "status":
                return await _mark_ready(db, job_id, token, _status_reply(link, job))
            if not text:
                await db.rollback()
                await _fail_generation(job_id, token, "empty_message", retryable=False)
                return False
            if not settings.AI_ENABLED or not endpoint_is_local(settings.AI_COMPATIBLE_BASE_URL):
                await db.rollback()
                await _fail_generation(job_id, token, "local_ai_unavailable", retryable=False)
                return False
            resumed = await _resume_generation(db, job, user.id, token)
            if resumed is not None:
                return resumed
            await PlatformConfigService(db).ensure_module_enabled("ai")
            version = await messaging_prompt(db, user.id)
            if version is None or not prompt_valid(version):
                await db.rollback()
                await _fail_generation(job_id, token, "local_prompt_missing", retryable=False)
                return False
            try:
                ensure_text_allowed(
                    policy,
                    provider_key=version.provider_key,
                    base_url=settings.AI_COMPATIBLE_BASE_URL,
                )
            except PolicyViolation:
                await db.rollback()
                await _fail_generation(job_id, token, "processing_policy_blocked", retryable=False)
                return False
            run_id = job.ai_run_id or uid()
            prompt_version_id = job.prompt_version_id or version.id
            if not await _transition_claim(
                db,
                job_id,
                token,
                ("generating",),
                ai_run_id=run_id,
                ai_run_phase="reserved",
                prompt_version_id=prompt_version_id,
            ):
                await db.rollback()
                return False
            # Persist the initial run and release the connection before inference.
            await db.commit()
            inference_started = perf_counter()
            try:
                async with asyncio.timeout(
                    min(
                        120.0,
                        settings.AI_REQUEST_TIMEOUT_SECONDS,
                        max(1.0, settings.MESSAGING_LEASE_SECONDS - DELIVERY_LEASE_MARGIN_SECONDS),
                    )
                ):
                    run = await AiRunService(db).run_prompt(
                        user,
                        prompt_template_key=None,
                        prompt_version_id=prompt_version_id,
                        variables={"user_message": text},
                        retrieval_query=None,
                        document_ids=[],
                        top_k=4,
                        review_required=False,
                        commit=True,
                        run_id=run_id,
                        origin="messaging",
                    )
            except TimeoutError:
                await db.rollback()
                await _fail_generation(job_id, token, "ai_timeout", retryable=True)
                return False
            except HTTPException as exc:
                await db.rollback()
                code, retryable = _classify_ai_failure(exc)
                await _fail_generation(job_id, token, code, retryable=retryable)
                return False
            except DBAPIError:
                await db.rollback()
                raise
            except Exception:
                await db.rollback()
                await _fail_generation(job_id, token, "ai_execution_failed", retryable=False)
                return False
            messaging_inference_latency_ms.observe((perf_counter() - inference_started) * 1000)
            reply = shorten_reply((run.output_text or "").strip())
            if not reply:
                await _fail_generation(job_id, token, "empty_ai_response", retryable=False)
                return False
            changed = await _transition_claim(
                db,
                job_id,
                token,
                ("generating",),
                reply=reply,
                ai_run_id=run.id,
                ai_run_phase="completed",
                prompt_version_id=getattr(run, "prompt_version_id", prompt_version_id),
                status="ready_to_send",
                lease_expires_at=func.clock_timestamp()
                + timedelta(seconds=settings.MESSAGING_LEASE_SECONDS),
                error=None,
            )
            if not changed:
                await db.rollback()
                logger.warning("Messaging generation fenced out for job %s", job_id)
                return False
            await db.commit()
            return True
    except DBAPIError:
        raise
    except Exception:
        logger.exception("Messaging generation failed for job %s", job_id)
        await _fail_generation(job_id, token, "ai_execution_failed", retryable=False)
        return False


async def _terminalize_ready_send(db, job_id: str, token: str, code: str) -> None:
    changed = await _transition_claim(
        db,
        job_id,
        token,
        ("ready_to_send",),
        status="failed",
        error=code,
        completed_at=func.clock_timestamp(),
        claim_token=None,
        lease_expires_at=None,
    )
    if changed:
        await db.commit()
    else:
        await db.rollback()


async def _defer_before_send(job_id: str, token: str, exc: DeliveryError) -> None:
    """Record a pre-I/O gate denial without turning it into uncertain delivery.

    No provider call has happened, so a retryable denial returns to
    ``ready_to_send``. The claim's attempt increment is refunded so admission
    pressure does not consume the provider delivery budget. Non-retryable
    denials and retries beyond the queue deadline fail explicitly.
    """
    async with SessionLocal() as db:
        row = (
            await db.execute(
                select(MessagingJob, func.clock_timestamp())
                .where(
                    MessagingJob.id == job_id,
                    MessagingJob.claim_token == token,
                    MessagingJob.status == "ready_to_send",
                    MessagingJob.send_token.is_(None),
                    _live_lease(),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if row is None:
            await db.rollback()
            return
        job, current_time = row
        values = {
            "error": exc.code,
            "claim_token": None,
            "lease_expires_at": None,
        }
        if not exc.retryable:
            values.update(status="failed", completed_at=func.clock_timestamp())
        else:
            delay = max(1, exc.retry_after_seconds or backoff_seconds(job.delivery_attempt_count))
            remaining = (job.deadline_at - current_time).total_seconds()
            if remaining <= 0:
                values.update(
                    status="failed",
                    error="queue_age_exceeded",
                    completed_at=func.clock_timestamp(),
                )
            elif delay > remaining:
                values.update(
                    status="failed",
                    error="retry_after_exceeds_queue_age",
                    completed_at=func.clock_timestamp(),
                )
            else:
                next_attempt = func.clock_timestamp() + timedelta(seconds=delay)
                values.update(
                    next_attempt_at=next_attempt,
                    retry_after_at=next_attempt,
                    admission_deferrals=MessagingJob.admission_deferrals + 1,
                    attempt_count=func.greatest(MessagingJob.attempt_count - 1, 0),
                    delivery_attempt_count=func.greatest(
                        MessagingJob.delivery_attempt_count - 1, 0
                    ),
                )
        changed = await db.execute(
            update(MessagingJob)
            .where(
                MessagingJob.id == job_id,
                MessagingJob.claim_token == token,
                MessagingJob.status == "ready_to_send",
                MessagingJob.send_token.is_(None),
                _live_lease(),
            )
            .values(**values)
            .returning(MessagingJob.id)
        )
        if changed.scalar_one_or_none() is None:
            await db.rollback()
            return
        await _audit_transaction(db, job_id, "messaging.send_deferred", exc.code)
        await db.commit()


async def _authorize_send(  # noqa: PLR0911
    job_id: str, token: str
) -> DeliveryContext | None:
    """Last database fence before irreversible provider I/O.

    Binding, generation, owner eligibility, policy, WhatsApp window, lease and
    queue deadline are all rechecked under the owner/installation/link locks.
    The returned context is immutable and is committed before the network call.
    """
    async with SessionLocal() as db:
        loaded = await _load_claim(db, job_id, token, ("ready_to_send",))
        if loaded is None:
            await _fail_orphan(job_id, token, "channel_unavailable")
            return None
        job, link, user = loaded
        link = await lock_link(db, link)
        if (
            link.status != "active"
            or link.provider != job.provider
            or link.binding_epoch != job.binding_epoch
            or link.installation_scope != job.installation_scope
            or link.installation_id != job.installation_id
            or link.generation != job.installation_generation
            or link.address != job.recipient_address
            or not eligible(user)
            or not window_open(link)
            or not settings.MESSAGING_ENABLED
        ):
            await _terminalize_ready_send(db, job_id, token, "channel_unavailable")
            return None
        try:
            authorization = await messaging_authorization(db, link, user.id)
        except MessagingAccessDenied as exc:
            await _terminalize_ready_send(db, job_id, token, exc.code)
            return None
        policy = job_policy(authorization, job.processing_policy)
        if not external_delivery_allowed(policy):
            await _terminalize_ready_send(db, job_id, token, "processing_policy_blocked")
            return None
        credentials = await installation_credentials_by_link(db, link)
        if credentials is None:
            await _terminalize_ready_send(db, job_id, token, "channel_unavailable")
            return None
        context = DeliveryContext(
            job_id=job.id,
            token=token,
            provider=link.provider,
            address=link.address,
            body=job.reply or job.text,
            credentials=credentials,
        )
        transitioned = await db.execute(
            update(MessagingJob)
            .where(
                MessagingJob.id == job.id,
                MessagingJob.claim_token == token,
                MessagingJob.status == "ready_to_send",
                MessagingJob.send_token.is_(None),
                MessagingJob.binding_epoch == job.binding_epoch,
                MessagingJob.installation_scope == job.installation_scope,
                MessagingJob.installation_generation == link.generation,
                MessagingJob.recipient_address == link.address,
                _live_lease(),
                _before_deadline(),
            )
            .values(
                status="sending",
                send_token=token,
                lease_expires_at=func.clock_timestamp()
                + timedelta(
                    seconds=settings.MESSAGING_SEND_TIMEOUT_SECONDS + DELIVERY_LEASE_MARGIN_SECONDS
                ),
                error=None,
            )
            .returning(MessagingJob.id)
        )
        if transitioned.scalar_one_or_none() is None:
            await db.rollback()
            return None
        await db.commit()
        return context


async def _record_success(job_id: str, token: str, provider_message_id: str) -> None:
    async with SessionLocal() as db:
        applied = await db.execute(
            update(MessagingJob)
            .where(
                MessagingJob.id == job_id,
                MessagingJob.send_token == token,
                MessagingJob.provider_message_id.is_(None),
                MessagingJob.status.in_(("sending", "uncertain")),
            )
            .values(
                status="accepted",
                delivery_status="accepted",
                provider_message_id=provider_message_id,
                provider_accepted_at=func.clock_timestamp(),
                completed_at=func.clock_timestamp(),
                error=None,
                claim_token=None,
                lease_expires_at=None,
            )
            .returning(MessagingJob.id)
        )
        if applied.scalar_one_or_none() is None:
            await db.rollback()
            return
        await _audit_transaction(db, job_id, "messaging.message_accepted")
        await db.commit()
        try:
            # Acceptance must remain durable even when receipt correlation fails.
            job = await db.scalar(
                select(MessagingJob)
                .where(MessagingJob.id == job_id)
                .with_for_update(skip_locked=True)
            )
            if job is not None:
                await reconcile_receipts(db, job)
            await db.commit()
        except Exception as exc:
            await db.rollback()
            logger.warning("Messaging receipt reconciliation deferred (%s)", type(exc).__name__)


async def _record_failure(job_id: str, token: str, exc: DeliveryError) -> None:
    async with SessionLocal() as db:
        row = (
            await db.execute(
                select(MessagingJob, func.clock_timestamp())
                .where(
                    MessagingJob.id == job_id,
                    MessagingJob.claim_token == token,
                    MessagingJob.send_token == token,
                    MessagingJob.status == "sending",
                    _live_lease(),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if row is None:
            await db.rollback()
            return
        current, current_time = row
        values = {"error": exc.code, "claim_token": None, "lease_expires_at": None}
        if exc.uncertain:
            values.update(
                status="uncertain", delivery_status="uncertain", completed_at=func.clock_timestamp()
            )
        elif (
            exc.retryable
            and current.delivery_attempt_count < settings.MESSAGING_MAX_DELIVERY_ATTEMPTS
        ):
            delay = backoff_seconds(current.delivery_attempt_count, exc.retry_after_seconds)
            remaining = (current.deadline_at - current_time).total_seconds()
            if remaining <= 0:
                values.update(
                    status="failed",
                    error="queue_age_exceeded",
                    completed_at=func.clock_timestamp(),
                )
            elif delay > remaining:
                values.update(
                    status="failed",
                    error="retry_after_exceeds_queue_age",
                    completed_at=func.clock_timestamp(),
                )
            else:
                next_attempt = func.clock_timestamp() + timedelta(seconds=delay)
                values.update(
                    status="ready_to_send",
                    next_attempt_at=next_attempt,
                    retry_after_at=next_attempt,
                )
        else:
            values.update(status="failed", completed_at=func.clock_timestamp())
        changed = await db.execute(
            update(MessagingJob)
            .where(
                MessagingJob.id == job_id,
                MessagingJob.claim_token == token,
                MessagingJob.send_token == token,
                MessagingJob.status == "sending",
                _live_lease(),
            )
            .values(**values)
            .returning(MessagingJob.id)
        )
        if changed.scalar_one_or_none() is None:
            await db.rollback()
            return
        await _audit_transaction(db, job_id, "messaging.message_failed", exc.code)
        await db.commit()
        messaging_failures_total.labels(stage="delivery").inc()
        if exc.uncertain:
            messaging_uncertain_total.inc()


def _gate_scope(scope: SendScope) -> SendGateScope:
    return SendGateScope(
        provider=scope.provider,
        account_scope=scope.installation_scope,
        recipient=scope.recipient_address,
    )


async def _best_effort_send_result(scope: SendScope, outcome: str) -> None:
    """Circuit/metric state is advisory and must never erase provider evidence."""
    try:
        await record_send_result(_gate_scope(scope), outcome=outcome)
    except Exception as exc:
        logger.warning("Messaging circuit update failed (%s)", type(exc).__name__)


async def _persist_known_acceptance(job_id: str, token: str, provider_message_id: str) -> bool:
    """Persist a known provider acceptance with bounded DB retries.

    The provider call is never repeated. If every persistence attempt fails the
    job remains ``sending`` and recovery will surface it as uncertain rather
    than silently claiming success or resending.
    """
    for attempt in range(ACCEPTANCE_PERSIST_ATTEMPTS):
        if attempt:
            await asyncio.sleep(ACCEPTANCE_PERSIST_DELAYS[attempt])
        try:
            await _record_success(job_id, token, provider_message_id)
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if attempt == ACCEPTANCE_PERSIST_ATTEMPTS - 1:
                logger.exception(
                    "Messaging acceptance persistence failed for job %s (%s)",
                    job_id,
                    type(exc).__name__,
                )
    return False


async def send(client: httpx.AsyncClient, job_id: str, token: str) -> None:
    try:
        scope = await _load_gate_scope(job_id, token)
    except DBAPIError:
        raise
    if scope is None:
        await _fail_orphan(job_id, token, "channel_unavailable")
        return
    # The shared gate runs on a credential-free claim snapshot, before the final
    # binding/credential fence. A slow gate therefore cannot authorize a stale
    # destination: the fence below sees any revocation that happened meanwhile.
    try:
        await admit_send(_gate_scope(scope))
    except DeliveryError as exc:
        await _defer_before_send(job_id, token, exc)
        return
    try:
        context = await _authorize_send(job_id, token)
    except DBAPIError:
        raise
    if context is None:
        return
    delivery_started = perf_counter()
    try:
        async with asyncio.timeout(settings.MESSAGING_SEND_TIMEOUT_SECONDS):
            result = await get_adapter(context.provider).send(
                client, context.address, context.body, context.credentials
            )
    except DeliveryError as exc:
        await _record_failure(context.job_id, token, exc)
        await _best_effort_send_result(scope, classify_delivery_failure(exc))
        return
    except TimeoutError:
        timeout = DeliveryError("delivery_timeout", uncertain=True)
        await _record_failure(context.job_id, token, timeout)
        await _best_effort_send_result(scope, classify_delivery_failure(timeout))
        return
    except asyncio.CancelledError:
        # The request may already have reached the provider. Leave the durable
        # send token and lease in place so recovery marks it uncertain.
        raise
    except Exception:
        unconfirmed = DeliveryError("delivery_unconfirmed", uncertain=True)
        await _record_failure(context.job_id, token, unconfirmed)
        await _best_effort_send_result(scope, classify_delivery_failure(unconfirmed))
        return
    # Known provider success is persisted first; telemetry is strictly advisory.
    await _persist_known_acceptance(context.job_id, token, result.provider_message_id)
    messaging_delivery_latency_ms.observe((perf_counter() - delivery_started) * 1000)
    await _best_effort_send_result(scope, "success")


async def process(client: httpx.AsyncClient, job_id: str, token: str) -> None:
    try:
        ready = await generate(job_id, token)
        if ready:
            await send(client, job_id, token)
    except DBAPIError:
        raise
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Messaging job processing failed for job %s", job_id)


async def _heartbeat() -> None:
    try:
        from backend.core.cache import get_redis_client  # noqa: PLC0415

        async with SessionLocal() as db:
            rows = (
                await db.execute(
                    select(MessagingJob.status, func.count())
                    .where(MessagingJob.status.in_(ACTIVE_QUEUE_STATUSES))
                    .group_by(MessagingJob.status)
                )
            ).all()
            oldest_pending = await db.scalar(
                select(func.min(MessagingJob.created_at)).where(MessagingJob.status == "pending")
            )
            oldest_ready = await db.scalar(
                select(func.min(MessagingJob.created_at)).where(
                    MessagingJob.status == "ready_to_send",
                    MessagingJob.next_attempt_at <= func.clock_timestamp(),
                )
            )
            oldest_receipt = await db.scalar(
                select(func.min(MessagingReceipt.received_at)).where(
                    MessagingReceipt.applied_at.is_(None)
                )
            )
        counts = dict(rows)
        # Only active states are gauges here. Terminal counts are operational
        # history, not current queue depth; resetting them to zero would lie.
        for status in ACTIVE_QUEUE_STATUSES:
            messaging_queue_depth.labels(status=status).set(counts.get(status, 0))
        current = now()
        messaging_oldest_pending_seconds.set(
            max(0, (current - oldest_pending).total_seconds()) if oldest_pending else 0
        )
        messaging_oldest_ready_seconds.set(
            max(0, (current - oldest_ready).total_seconds()) if oldest_ready else 0
        )
        messaging_receipt_lag_seconds.set(
            max(0, (current - oldest_receipt).total_seconds()) if oldest_receipt else 0
        )
        heartbeat_at = now()
        WORKER_PROGRESS["heartbeat_at"] = heartbeat_at.timestamp()
        await get_redis_client().set(
            f"ga:messaging:worker:health:{WORKER_INSTANCE}",
            json.dumps(
                {
                    **WORKER_PROGRESS,
                    "heartbeat_at": heartbeat_at.isoformat(),
                }
            ),
            ex=max(HEARTBEAT_TTL_SECONDS, settings.MESSAGING_WORKER_HEARTBEAT_SECONDS * 3),
        )
        messaging_worker_heartbeat_total.inc()
    except Exception:
        logger.warning("Messaging worker heartbeat could not be recorded", exc_info=True)


async def _cleanup_loop() -> None:
    async with SessionLocal() as db:
        totals = {
            "ai_runs": 0,
            "pairs": 0,
            "inbox": 0,
            "jobs": 0,
            "receipts": 0,
            "outbound_requests": 0,
        }
        for _ in range(CLEANUP_MAX_BATCHES):
            result = await cleanup_content(db)
            for kind, count in result.items():
                totals[kind] += count
                if count:
                    messaging_cleanup_total.labels(kind=kind).inc(count)
            if max(result.values(), default=0) < MESSAGING_CLEANUP_BATCH_SIZE:
                break
        else:
            logger.warning("Messaging cleanup reached its per-run batch limit: %s", totals)
        logger.info("Messaging cleanup removed %s", totals)
        WORKER_PROGRESS["cleanup_at"] = now().timestamp()


async def _recover_queue() -> None:
    async with SessionLocal() as db:
        await _recover_expired(db)
        await reconcile_pending_receipts(db)
        await db.commit()
        WORKER_PROGRESS["recovery_at"] = now().timestamp()


async def main():
    if not settings.MESSAGING_ENABLED:
        logger.info("Messaging is disabled; worker was not started")
        return
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    from .supervisor import supervise  # noqa: PLC0415

    metrics_server = None
    if settings.MESSAGING_METRICS_PORT:
        from prometheus_client import start_http_server  # noqa: PLC0415

        metrics_server, _thread = start_http_server(settings.MESSAGING_METRICS_PORT)
    try:
        await supervise(
            claim=claim,
            process=process,
            recover=_recover_queue,
            cleanup=_cleanup_loop,
            heartbeat=_heartbeat,
        )
    finally:
        if metrics_server is not None:
            metrics_server.shutdown()
            metrics_server.server_close()
        await engine.dispose()
        from backend.core.cache import get_redis_client  # noqa: PLC0415
        from backend.modules.ai.providers import close_ai_provider_http_clients  # noqa: PLC0415

        await get_redis_client().aclose()
        await close_ai_provider_http_clients()


if __name__ == "__main__":
    asyncio.run(main())
