"""Bounded, crash-safe PostgreSQL queue worker for messaging.

State machine::

    pending -> generating -> ready_to_send -> sending -> accepted
                          \\-> failed / cancelled / uncertain

Database transactions are short and never span provider or LLM I/O. A claim
token fences every transition. A job that may already have reached a provider
is never automatically resent.
"""

import asyncio
import logging
import os
import secrets
import socket
from datetime import timedelta
from http import HTTPStatus
from time import perf_counter

import httpx
from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import aliased

from backend.core.config import settings
from backend.core.db.session import SessionLocal, engine
from backend.core.processing_policy import (
    PolicyViolation,
    endpoint_is_local,
    ensure_text_allowed,
    resolve_policy,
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
    messaging_queue_claims_total,
    messaging_queue_depth,
    messaging_uncertain_total,
    messaging_worker_heartbeat_total,
)
from .models import MessagingJob, MessagingLink, now, uid
from .providers import DeliveryError, ProviderCredentials
from .readiness import messaging_prompt, prompt_valid
from .send_limits import admit_send, record_send_result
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
WORKER_INSTANCE = f"{socket.gethostname()}:{os.getpid()}:{uid()}"


def backoff_seconds(attempt: int, retry_after_seconds: int | None = None) -> int:
    exponent = max(0, min(attempt - 1, 10))
    base = settings.MESSAGING_RETRY_BASE_SECONDS * (2**exponent)
    delay = min(base, settings.MESSAGING_RETRY_MAX_SECONDS)
    if retry_after_seconds:
        delay = max(delay, retry_after_seconds)
    jitter = secrets.randbelow(max(1, delay // 5 + 1))
    return delay + jitter


def _help_reply() -> str:
    return (
        "Available commands:\n"
        + "\n".join(help_lines())
        + "\nPlain messages are treated as questions."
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


async def _audit(job: MessagingJob, action: str, code: str | None = None) -> None:
    try:
        async with SessionLocal() as db:
            link = await db.get(MessagingLink, job.link_id)
            tenant = link.user_id if link else "deployment"
            await IntegrationRegistry(db, credential_cipher()).audit(
                tenant,
                None,
                link.user_id if link else None,
                action,
                {
                    "job_id": job.id,
                    "provider": job.provider,
                    "installation_id": job.installation_id,
                    "error_code": code,
                },
            )
            await db.commit()
    except Exception:
        logger.warning("Messaging audit write failed for job %s", job.id)


async def _recover_expired(db) -> None:
    current = now()
    await _recover_batch(
        db,
        (
            MessagingJob.status.in_(("pending", "ready_to_send")),
            MessagingJob.created_at
            < current - timedelta(seconds=settings.MESSAGING_MAX_QUEUE_AGE_SECONDS),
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
    await _recover_batch(
        db,
        (
            MessagingJob.status.in_(("generating", "ready_to_send")),
            MessagingJob.attempt_count >= settings.MESSAGING_MAX_ATTEMPTS,
            (MessagingJob.lease_expires_at.is_(None) | (MessagingJob.lease_expires_at < current)),
        ),
        status="failed",
        error="attempts_exhausted",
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
            MessagingJob.ai_run_id.is_not(None),
            MessagingJob.reply.is_not(None),
        ),
        status="ready_to_send",
        claim_token=None,
        lease_expires_at=None,
        next_attempt_at=current,
    )
    await _recover_batch(
        db,
        (
            MessagingJob.status == "generating",
            MessagingJob.lease_expires_at.is_not(None),
            MessagingJob.lease_expires_at < current,
        ),
        status="pending",
        claim_token=None,
        lease_expires_at=None,
        next_attempt_at=current,
    )
    await _recover_batch(
        db,
        (
            MessagingJob.status == "ready_to_send",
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
    await db.execute(
        update(MessagingJob)
        .where(MessagingJob.id.in_(candidates))
        .values(
            **values,
        )
    )


async def claim() -> tuple[str, str] | None:
    async with SessionLocal() as db:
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
        claimable = (MessagingJob.status == "pending") | (
            (MessagingJob.status == "ready_to_send") & MessagingJob.lease_expires_at.is_(None)
        )
        job = await db.scalar(
            select(MessagingJob)
            .where(
                claimable,
                MessagingJob.attempt_count < settings.MESSAGING_MAX_ATTEMPTS,
                MessagingJob.next_attempt_at <= now(),
                ~earlier_exists,
            )
            .order_by(MessagingJob.created_at, MessagingJob.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            await db.commit()
            return None
        token = str(uid())
        job.status = "generating" if job.status == "pending" else "ready_to_send"
        job.claim_token = token
        job.lease_expires_at = now() + timedelta(seconds=settings.MESSAGING_LEASE_SECONDS)
        job.attempt_count += 1
        job.started_at = now()
        job_id = job.id
        await db.commit()
        messaging_queue_claims_total.inc()
        return job_id, token


async def _load_claimed(
    db, job_id: str, token: str, expected: tuple[str, ...]
) -> tuple[MessagingJob, MessagingLink, User, ProviderCredentials] | None:
    job = await db.scalar(
        select(MessagingJob)
        .where(
            MessagingJob.id == job_id,
            MessagingJob.claim_token == token,
            MessagingJob.status.in_(expected),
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
        or job.installation_scope != link.installation_scope
        or job.installation_id != link.installation_id
        or job.binding_epoch != link.binding_epoch
        or job.installation_generation != link.generation
        or job.recipient_address != link.address
        or job.lease_expires_at is None
        or job.lease_expires_at <= now()
    ):
        return None
    if link.provider == "whatsapp" and not settings.MESSAGING_WHATSAPP_ENABLED:
        return None
    credentials = await installation_credentials_by_link(db, link)
    if credentials is None:
        return None
    return job, link, user, credentials


async def _fail_orphan(job_id: str, token: str, code: str) -> None:
    async with SessionLocal() as db:
        await db.execute(
            update(MessagingJob)
            .where(
                MessagingJob.id == job_id,
                MessagingJob.claim_token == token,
                MessagingJob.status.in_(("generating", "ready_to_send")),
            )
            .values(
                status="failed",
                error=code,
                completed_at=now(),
                claim_token=None,
                lease_expires_at=None,
            )
        )
        await db.commit()


async def _fail_generation(job_id: str, token: str, code: str, *, retryable: bool) -> None:
    async with SessionLocal() as db:
        job = await db.scalar(
            select(MessagingJob).where(
                MessagingJob.id == job_id,
                MessagingJob.claim_token == token,
                MessagingJob.status == "generating",
            )
        )
        if job is None:
            return
        messaging_failures_total.labels(stage="generation").inc()
        if retryable and job.attempt_count < settings.MESSAGING_MAX_ATTEMPTS:
            delay = backoff_seconds(job.attempt_count)
            job.status = "pending"
            job.error = code
            job.next_attempt_at = now() + timedelta(seconds=delay)
            job.claim_token = None
            job.lease_expires_at = None
        else:
            job.status = "failed"
            job.error = code
            job.completed_at = now()
            job.claim_token = None
            job.lease_expires_at = None
        await db.commit()
        await _audit(job, "messaging.generation_failed", code)


async def _resume_generation(db, job: MessagingJob, user_id: str, token: str) -> bool | None:
    """Reuse a completed correlated AI run; never repeat an ambiguous run."""
    if not job.ai_run_id:
        return None
    run = await AiRunService(db).repo.get_run_for_user(user_id, job.ai_run_id)
    if run is None:
        return None
    if run.status in {"failed", "cancelled"}:
        job.ai_run_id = None
        await db.commit()
        return None
    if run.status != "completed":
        await db.rollback()
        await _fail_generation(job.id, token, "ai_generation_uncertain", retryable=False)
        return False
    reply = shorten_reply((run.output_text or "").strip())
    if not reply:
        await db.rollback()
        await _fail_generation(job.id, token, "empty_ai_response", retryable=False)
        return False
    result = await db.execute(
        update(MessagingJob)
        .where(
            MessagingJob.id == job.id,
            MessagingJob.claim_token == token,
            MessagingJob.status == "generating",
        )
        .values(
            reply=reply,
            status="ready_to_send",
            lease_expires_at=now() + timedelta(seconds=settings.MESSAGING_LEASE_SECONDS),
            error=None,
        )
        .returning(MessagingJob.id)
    )
    await db.commit()
    return result.scalar_one_or_none() is not None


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
            if not external_delivery_allowed():
                await db.rollback()
                await _fail_generation(job_id, token, "processing_policy_blocked", retryable=False)
                return False
            if job.status == "ready_to_send":
                return True
            if job.direction == "outbound":
                job.status = "ready_to_send"
                job.lease_expires_at = now() + timedelta(seconds=settings.MESSAGING_LEASE_SECONDS)
                await db.commit()
                return True
            command, text = _command(job.text)
            if command == "unknown" or (command == "ask" and not text):
                command = "help"
            if command == "help":
                job.reply = _help_reply()
                job.status = "ready_to_send"
                job.lease_expires_at = now() + timedelta(seconds=settings.MESSAGING_LEASE_SECONDS)
                await db.commit()
                return True
            if command == "status":
                job.reply = _status_reply(link, job)
                job.status = "ready_to_send"
                job.lease_expires_at = now() + timedelta(seconds=settings.MESSAGING_LEASE_SECONDS)
                await db.commit()
                return True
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
                    resolve_policy(),
                    provider_key=version.provider_key,
                    base_url=settings.AI_COMPATIBLE_BASE_URL,
                )
            except PolicyViolation:
                await db.rollback()
                await _fail_generation(job_id, token, "processing_policy_blocked", retryable=False)
                return False
            run_id = job.ai_run_id or uid()
            if job.ai_run_id is None:
                job.ai_run_id = run_id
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
                        prompt_version_id=version.id,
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
            result = await db.execute(
                update(MessagingJob)
                .where(
                    MessagingJob.id == job_id,
                    MessagingJob.claim_token == token,
                    MessagingJob.status == "generating",
                )
                .values(
                    reply=reply,
                    ai_run_id=run.id,
                    status="ready_to_send",
                    lease_expires_at=now() + timedelta(seconds=settings.MESSAGING_LEASE_SECONDS),
                    error=None,
                )
                .returning(MessagingJob.id)
            )
            await db.commit()
            if result.scalar_one_or_none() is None:
                logger.warning("Messaging generation fenced out for job %s", job_id)
                return False
            return True
    except DBAPIError:
        raise
    except Exception:
        logger.exception("Messaging generation failed for job %s", job_id)
        await _fail_generation(job_id, token, "ai_execution_failed", retryable=False)
        return False


async def _authorize_send(
    job_id: str, token: str
) -> tuple[str, str, str, ProviderCredentials, MessagingJob] | None:
    async with SessionLocal() as db:
        loaded = await _load_claimed(db, job_id, token, ("ready_to_send",))
        if loaded is None:
            await _fail_orphan(job_id, token, "channel_unavailable")
            return None
        job, link, _user, _credentials = loaded
        link = await lock_link(db, link)
        # Refresh all identity and credential state after acquiring locks.
        loaded = await _load_claimed(db, job_id, token, ("ready_to_send",))
        if loaded is None:
            await db.rollback()
            await _fail_orphan(job_id, token, "channel_unavailable")
            return None
        job, link, user, credentials = loaded
        provider, address, body = link.provider, link.address, job.reply or job.text
        # Re-check the current binding epoch under a row lock immediately before
        # the irreversible provider send authorization.
        current_link = await db.scalar(
            select(MessagingLink)
            .where(MessagingLink.id == link.id, MessagingLink.status == "active")
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            current_link is None
            or current_link.binding_epoch != job.binding_epoch
            or current_link.installation_scope != job.installation_scope
            or not eligible(user)
            or not window_open(current_link)
            or not settings.MESSAGING_ENABLED
        ):
            job.status = "failed"
            job.error = "channel_unavailable"
            job.completed_at = now()
            job.claim_token = None
            job.lease_expires_at = None
            await db.commit()
            return None
        if not external_delivery_allowed():
            job.status = "failed"
            job.error = "processing_policy_blocked"
            job.completed_at = now()
            job.claim_token = None
            job.lease_expires_at = None
            await db.commit()
            return None
        transitioned = await db.execute(
            update(MessagingJob)
            .where(
                MessagingJob.id == job.id,
                MessagingJob.claim_token == token,
                MessagingJob.status == "ready_to_send",
                MessagingJob.binding_epoch == job.binding_epoch,
                MessagingJob.installation_scope == job.installation_scope,
                MessagingJob.installation_generation == link.generation,
                MessagingJob.lease_expires_at > now(),
            )
            .values(
                status="sending",
                send_token=token,
                lease_expires_at=now()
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
        await db.refresh(job)
        return provider, address, body, credentials, job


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
                provider_accepted_at=now(),
                completed_at=now(),
                error=None,
                claim_token=None,
                lease_expires_at=None,
            )
            .returning(MessagingJob.id)
        )
        if applied.scalar_one_or_none() is None:
            await db.rollback()
            return
        job = await db.get(MessagingJob, job_id)
        if job is not None:
            # Receipts may have arrived before the provider ID was stored.
            await reconcile_receipts(db, job)
        await db.commit()
        job = await db.get(MessagingJob, job_id)
        if job:
            await _audit(job, "messaging.message_accepted")


async def _record_failure(job: MessagingJob, token: str, exc: DeliveryError) -> None:
    async with SessionLocal() as db:
        current = await db.scalar(
            select(MessagingJob)
            .where(MessagingJob.id == job.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if current is None or current.claim_token != token or current.status != "sending":
            return
        messaging_failures_total.labels(stage="delivery").inc()
        if exc.uncertain:
            messaging_uncertain_total.inc()
            current.status = "uncertain"
            current.delivery_status = "uncertain"
            current.completed_at = now()
            current.error = exc.code
            current.claim_token = None
            current.lease_expires_at = None
        elif exc.retryable and current.attempt_count < settings.MESSAGING_MAX_ATTEMPTS:
            delay = backoff_seconds(current.attempt_count, exc.retry_after_seconds)
            remaining = (
                settings.MESSAGING_MAX_QUEUE_AGE_SECONDS
                - (now() - current.created_at).total_seconds()
            )
            if delay > remaining:
                current.status = "failed"
                current.error = "retry_after_exceeds_queue_age"
                current.completed_at = now()
            else:
                current.status = "ready_to_send"
                current.error = exc.code
                current.next_attempt_at = now() + timedelta(seconds=delay)
                current.retry_after_at = current.next_attempt_at
            current.claim_token = None
            current.lease_expires_at = None
        else:
            current.status = "failed"
            current.error = exc.code
            current.completed_at = now()
            current.claim_token = None
            current.lease_expires_at = None
        await db.commit()
        await _audit(current, "messaging.message_failed", exc.code)


async def send(client: httpx.AsyncClient, job_id: str, token: str) -> None:
    try:
        authorized = await _authorize_send(job_id, token)
    except DBAPIError:
        raise
    if authorized is None:
        return
    provider, address, text, credentials, job = authorized
    delivery_started = perf_counter()
    provider_started = False
    try:
        await admit_send(provider)
        provider_started = True
        async with asyncio.timeout(settings.MESSAGING_SEND_TIMEOUT_SECONDS):
            result = await get_adapter(provider).send(client, address, text, credentials)
    except DeliveryError as exc:
        if provider_started:
            await record_send_result(provider, failed=True)
        await _record_failure(job, token, exc)
        return
    except TimeoutError:
        await record_send_result(provider, failed=True)
        await _record_failure(job, token, DeliveryError("delivery_timeout", uncertain=True))
        return
    except Exception:
        if provider_started:
            await record_send_result(provider, failed=True)
        await _record_failure(job, token, DeliveryError("delivery_unconfirmed", uncertain=True))
        return
    await record_send_result(provider, failed=False)
    messaging_delivery_latency_ms.observe((perf_counter() - delivery_started) * 1000)
    await _record_success(job_id, token, result.provider_message_id)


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
            oldest = await db.scalar(
                select(func.min(MessagingJob.created_at)).where(
                    MessagingJob.status.in_(ACTIVE_QUEUE_STATUSES)
                )
            )
        counts = dict(rows)
        for status in (*ACTIVE_QUEUE_STATUSES, "accepted", "failed", "cancelled", "uncertain"):
            messaging_queue_depth.labels(status=status).set(counts.get(status, 0))
        messaging_oldest_pending_seconds.set(
            max(0, (now() - oldest).total_seconds()) if oldest else 0
        )
        await get_redis_client().set(
            f"ga:messaging:worker:health:{WORKER_INSTANCE}",
            now().isoformat(),
            ex=max(HEARTBEAT_TTL_SECONDS, settings.MESSAGING_WORKER_HEARTBEAT_SECONDS * 3),
        )
        messaging_worker_heartbeat_total.inc()
    except Exception:
        logger.debug("Messaging worker heartbeat could not be recorded")


async def _cleanup_loop() -> None:
    async with SessionLocal() as db:
        try:
            totals = {"ai_runs": 0, "pairs": 0, "inbox": 0, "jobs": 0, "receipts": 0}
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
        except Exception:
            logger.exception("Messaging cleanup failed")


async def _recover_queue() -> None:
    async with SessionLocal() as db:
        await _recover_expired(db)
        await reconcile_pending_receipts(db)
        await db.commit()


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
