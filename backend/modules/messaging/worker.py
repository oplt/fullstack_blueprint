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
import secrets
import socket
from datetime import timedelta
from time import perf_counter

import httpx
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import aliased

from backend.core.config import settings
from backend.core.db.session import SessionLocal, engine
from backend.core.processing_policy import PolicyViolation, ensure_text_allowed, resolve_policy
from backend.modules.ai.models import AiPromptTemplate, AiPromptVersion
from backend.modules.ai.runs import AiRunService
from backend.modules.identity.models import User
from backend.modules.integrations.service import IntegrationRegistry
from backend.modules.platform.service import PlatformConfigService

from .installations import credential_cipher, installation_credentials
from .metrics import (
    messaging_cleanup_total,
    messaging_delivery_latency_ms,
    messaging_failures_total,
    messaging_inference_latency_ms,
    messaging_queue_claims_total,
    messaging_uncertain_total,
    messaging_worker_heartbeat_total,
)
from .models import MessagingInstallation, MessagingJob, MessagingLink, now, uid
from .providers import DeliveryError, ProviderCredentials, deliver
from .service import (
    cleanup as cleanup_content,
)
from .service import (
    eligible,
    external_delivery_allowed,
    window_open,
)

logger = logging.getLogger(__name__)

ACTIVE_QUEUE_STATUSES = ("pending", "generating", "ready_to_send", "sending")
MAX_REPLY_LENGTH = 1800
SHORTENED_REPLY_LENGTH = 1760
DELIVERY_LEASE_MARGIN_SECONDS = 30
HEARTBEAT_TTL_SECONDS = 60
DEFAULT_RETRY_AFTER_SECONDS = 5


def backoff_seconds(attempt: int, retry_after_seconds: int | None = None) -> int:
    exponent = max(0, min(attempt - 1, 10))
    base = settings.MESSAGING_RETRY_BASE_SECONDS * (2**exponent)
    delay = min(base, settings.MESSAGING_RETRY_MAX_SECONDS)
    if retry_after_seconds:
        delay = max(delay, min(retry_after_seconds, settings.MESSAGING_RETRY_MAX_SECONDS))
    jitter = secrets.randbelow(max(1, delay // 5 + 1))
    return min(settings.MESSAGING_RETRY_MAX_SECONDS, delay + jitter)


def _help_reply() -> str:
    return (
        "Available commands:\n"
        "/help - show this message\n"
        "/status - show this link and queue status\n"
        "/ask <question> - ask the workspace assistant\n"
        "Anything else is treated as a question."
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
    stripped = text.strip()
    if stripped == "/help":
        return "help", stripped
    if stripped == "/status":
        return "status", stripped
    if stripped.startswith("/ask "):
        return "ask", stripped.removeprefix("/ask ").strip()
    return None, stripped


def shorten_reply(reply: str) -> str:
    if len(reply) <= MAX_REPLY_LENGTH:
        return reply
    return reply[:SHORTENED_REPLY_LENGTH] + "\n[Response shortened]"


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
    recovered = await db.execute(
        update(MessagingJob)
        .where(
            MessagingJob.status == "sending",
            MessagingJob.lease_expires_at.is_not(None),
            MessagingJob.lease_expires_at < current,
        )
        .values(
            status="uncertain",
            error="delivery_unconfirmed",
            delivery_status="uncertain",
            completed_at=current,
            claim_token=None,
            lease_expires_at=None,
        )
    )
    # A completed AI run whose worker crashed before recording ready_to_send can
    # be advanced without generating again.
    completed = await db.execute(
        update(MessagingJob)
        .where(
            MessagingJob.status == "generating",
            MessagingJob.lease_expires_at.is_not(None),
            MessagingJob.lease_expires_at < current,
            MessagingJob.ai_run_id.is_not(None),
            MessagingJob.reply.is_not(None),
        )
        .values(
            status="ready_to_send",
            claim_token=None,
            lease_expires_at=None,
            next_attempt_at=current,
        )
    )
    safe = await db.execute(
        update(MessagingJob)
        .where(
            MessagingJob.status.in_(("generating", "ready_to_send")),
            MessagingJob.lease_expires_at.is_not(None),
            MessagingJob.lease_expires_at < current,
        )
        .values(
            status="pending",
            claim_token=None,
            lease_expires_at=None,
            next_attempt_at=current,
        )
    )
    if (recovered.rowcount or completed.rowcount or safe.rowcount) and db.in_transaction():
        await db.commit()


async def claim() -> tuple[str, str] | None:
    async with SessionLocal() as db:
        await _recover_expired(db)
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
        job.status = "generating"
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
        select(MessagingJob).where(
            MessagingJob.id == job_id,
            MessagingJob.claim_token == token,
            MessagingJob.status.in_(expected),
        )
    )
    if job is None:
        return None
    link = await db.get(MessagingLink, job.link_id)
    user = await db.get(User, link.user_id) if link else None
    if link is None or user is None or link.status != "active":
        return None
    credentials = None
    if link.installation_id:
        installation = await db.get(MessagingInstallation, link.installation_id)
        if (
            installation is None
            or installation.status not in {"active", "degraded"}
            or installation.generation != link.generation
        ):
            return None
        credentials = installation_credentials(installation)
    else:
        from .providers import credentials_configured, env_credentials  # noqa: PLC0415

        credentials = env_credentials(link.provider)  # type: ignore[arg-type]
        if not credentials_configured(link.provider, credentials):  # type: ignore[arg-type]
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


async def generate(job_id: str, token: str) -> bool:  # noqa: C901, PLR0911, PLR0912, PLR0915
    try:
        async with SessionLocal() as db:
            loaded = await _load_claimed(db, job_id, token, ("generating",))
            if loaded is None:
                await _fail_generation(job_id, token, "channel_unavailable", retryable=False)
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
            if job.direction == "outbound":
                job.status = "ready_to_send"
                job.lease_expires_at = now() + timedelta(seconds=settings.MESSAGING_LEASE_SECONDS)
                await db.commit()
                return True
            command, text = _command(job.text)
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
            if not settings.AI_ENABLED or not settings.AI_COMPATIBLE_BASE_URL:
                await db.rollback()
                await _fail_generation(job_id, token, "local_ai_unavailable", retryable=False)
                return False
            await PlatformConfigService(db).ensure_module_enabled("ai")
            version = await db.scalar(
                select(AiPromptVersion)
                .join(AiPromptTemplate, AiPromptTemplate.active_version_id == AiPromptVersion.id)
                .where(
                    AiPromptTemplate.user_id == user.id,
                    AiPromptTemplate.key == "messaging",
                    AiPromptTemplate.is_active.is_(True),
                    AiPromptVersion.is_published.is_(True),
                    AiPromptVersion.prompt_template_id == AiPromptTemplate.id,
                    AiPromptVersion.provider_key == "openai_compatible",
                    AiPromptVersion.response_format == "text",
                )
            )
            if not version or "{user_message}" not in (version.user_prompt_template or ""):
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
            # Persist the initial run and release the connection before inference.
            await db.commit()
            inference_started = perf_counter()
            try:
                async with asyncio.timeout(min(120.0, settings.AI_REQUEST_TIMEOUT_SECONDS)):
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
                    )
            except TimeoutError:
                await db.rollback()
                await _fail_generation(job_id, token, "ai_timeout", retryable=True)
                return False
            except Exception:
                await db.rollback()
                await _fail_generation(job_id, token, "ai_execution_failed", retryable=True)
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
            )
            await db.commit()
            if result.rowcount != 1:
                logger.warning("Messaging generation fenced out for job %s", job_id)
                return False
            return True
    except DBAPIError:
        raise
    except Exception:
        logger.exception("Messaging generation failed for job %s", job_id)
        await _fail_generation(job_id, token, "ai_execution_failed", retryable=True)
        return False


async def _authorize_send(
    job_id: str, token: str
) -> tuple[str, str, str, ProviderCredentials, MessagingJob] | None:
    async with SessionLocal() as db:
        loaded = await _load_claimed(db, job_id, token, ("ready_to_send",))
        if loaded is None:
            await _fail_orphan(job_id, token, "channel_unavailable")
            return None
        job, link, user, credentials = loaded
        provider, address, body = link.provider, link.address, job.reply or job.text
        if not eligible(user) or not window_open(link):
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
        job.status = "sending"
        job.lease_expires_at = now() + timedelta(
            seconds=settings.MESSAGING_SEND_TIMEOUT_SECONDS + DELIVERY_LEASE_MARGIN_SECONDS
        )
        job.error = None
        snapshot = job
        await db.commit()
        return provider, address, body, credentials, snapshot


async def _record_success(job_id: str, provider_message_id: str) -> None:
    async with SessionLocal() as db:
        await db.execute(
            update(MessagingJob)
            .where(
                MessagingJob.id == job_id,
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
        )
        await db.commit()
        job = await db.get(MessagingJob, job_id)
        if job:
            await _audit(job, "messaging.message_accepted")


async def _record_failure(job: MessagingJob, token: str, exc: DeliveryError) -> None:
    async with SessionLocal() as db:
        current = await db.get(MessagingJob, job.id)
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
            current.status = "pending"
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
    try:
        async with asyncio.timeout(settings.MESSAGING_SEND_TIMEOUT_SECONDS):
            result = await deliver(client, provider, address, text, credentials)  # type: ignore[arg-type]
    except DeliveryError as exc:
        await _record_failure(job, token, exc)
        return
    except TimeoutError:
        await _record_failure(job, token, DeliveryError("delivery_timeout", uncertain=True))
        return
    except Exception:
        await _record_failure(job, token, DeliveryError("delivery_unconfirmed", uncertain=True))
        return
    messaging_delivery_latency_ms.observe((perf_counter() - delivery_started) * 1000)
    await _record_success(job_id, result.provider_message_id)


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

        await get_redis_client().set(
            f"ga:messaging:worker:health:{socket.gethostname()}",
            now().isoformat(),
            ex=HEARTBEAT_TTL_SECONDS,
        )
        messaging_worker_heartbeat_total.inc()
    except Exception:
        logger.debug("Messaging worker heartbeat could not be recorded")


async def _cleanup_loop() -> None:
    async with SessionLocal() as db:
        try:
            result = await cleanup_content(db)
            for kind, count in result.items():
                if count:
                    messaging_cleanup_total.labels(kind=kind).inc(count)
            logger.info("Messaging cleanup removed %s", result)
        except Exception:
            logger.exception("Messaging cleanup failed")


async def main():  # noqa: C901, PLR0912
    if not settings.MESSAGING_ENABLED:
        raise SystemExit("Messaging is disabled")
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    loop = asyncio.get_running_loop()
    next_cleanup = 0.0
    running: set[asyncio.Task] = set()
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.MESSAGING_SEND_TIMEOUT_SECONDS, connect=3),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            while True:
                if loop.time() >= next_cleanup:
                    await _cleanup_loop()
                    next_cleanup = loop.time() + 3600
                while len(running) < settings.MESSAGING_WORKER_CONCURRENCY:
                    claimed = await claim()
                    if not claimed:
                        break
                    task = asyncio.create_task(process(client, *claimed))
                    running.add(task)
                    task.add_done_callback(running.discard)
                await _heartbeat()
                if not running:
                    await asyncio.sleep(settings.MESSAGING_WORKER_POLL_SECONDS)
                else:
                    done, _pending = await asyncio.wait(
                        running, timeout=settings.MESSAGING_WORKER_POLL_SECONDS
                    )
                    for task in done:
                        if task.exception() is not None:
                            logger.error("Messaging worker task failed")
    finally:
        for task in running:
            task.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        await engine.dispose()
        from backend.modules.ai.providers import close_ai_provider_http_clients  # noqa: PLC0415

        await close_ai_provider_http_clients()


if __name__ == "__main__":
    asyncio.run(main())
