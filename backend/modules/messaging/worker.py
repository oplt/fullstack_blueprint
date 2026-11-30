"""One small supervised PostgreSQL queue worker; no new broker or SDK."""

import asyncio
import logging
from datetime import timedelta

import httpx
from sqlalchemy import delete, select, update

from backend.core.config import settings
from backend.core.db.session import SessionLocal, engine
from backend.modules.ai.models import AiPromptTemplate, AiPromptVersion
from backend.modules.ai.runs import AiRunService
from backend.modules.identity.models import User
from backend.modules.platform.service import PlatformConfigService

from .models import MessagingJob, MessagingLink, MessagingPair, now
from .providers import DeliveryError, configured, deliver
from .service import eligible, window_open

logger = logging.getLogger(__name__)

MAX_MESSAGE_LENGTH = 1800
SHORTENED_REPLY_LENGTH = 1760


async def claim() -> str | None:
    async with SessionLocal() as db:
        # A crashed worker cannot tell whether an external send succeeded. Do not auto-resend.
        await db.execute(
            update(MessagingJob)
            .where(
                MessagingJob.status == "processing",
                MessagingJob.started_at < now() - timedelta(minutes=10),
            )
            .values(status="uncertain", error="worker_interrupted")
        )
        job = await db.scalar(
            select(MessagingJob)
            .where(MessagingJob.status == "queued")
            .order_by(MessagingJob.created_at, MessagingJob.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job:
            job.status, job.started_at = "processing", now()
            job_id = job.id
        else:
            job_id = None
        await db.commit()
        return job_id


async def finish(job_id: str, status: str, error: str):
    async with SessionLocal() as db:
        await db.execute(
            update(MessagingJob)
            .where(MessagingJob.id == job_id, MessagingJob.status == "processing")
            .values(status=status, error=error)
        )
        await db.commit()


async def generate(job_id: str) -> str | None:
    async with SessionLocal() as db:
        job = await db.get(MessagingJob, job_id)
        if not job or job.status != "processing":
            return None
        link = await db.get(MessagingLink, job.link_id)
        user = await db.get(User, link.user_id) if link else None
        if not link or not eligible(user) or not configured(link.provider) or not window_open(link):
            raise DeliveryError("channel_unavailable")
        if job.direction == "outbound":
            return job.text
        if not settings.AI_ENABLED or not settings.AI_COMPATIBLE_BASE_URL:
            raise DeliveryError("local_ai_unavailable")
        await PlatformConfigService(db).ensure_module_enabled("ai")
        # Pin the published active version owned by this user. Never accept a
        # model selection from chat.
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
        if not version:
            raise DeliveryError("local_prompt_missing")
        # Intentionally no tools, workflow execution, memory or RAG in the remote channel default.
        async with asyncio.timeout(min(120.0, settings.AI_REQUEST_TIMEOUT_SECONDS)):
            run = await AiRunService(db).run_prompt(
                user,
                prompt_template_key=None,
                prompt_version_id=version.id,
                variables={"user_message": job.text},
                retrieval_query=None,
                document_ids=[],
                top_k=4,
                review_required=False,
                commit=False,
            )
        reply = (run.output_text or "").strip()
        if not reply:
            raise DeliveryError("empty_ai_response")
        if len(reply) > MAX_MESSAGE_LENGTH:
            reply = reply[:SHORTENED_REPLY_LENGTH] + "\n[Response shortened]"
        # Keep the AI run and generated text atomically; do not send before persistence.
        result = await db.execute(
            update(MessagingJob)
            .where(MessagingJob.id == job_id, MessagingJob.status == "processing")
            .values(reply=reply)
        )
        if result.rowcount != 1:
            await db.rollback()
            return None
        await db.commit()
        return reply


async def process(client: httpx.AsyncClient, job_id: str):  # noqa: C901
    try:
        text = await generate(job_id)
        if text is None:
            return
    except DeliveryError as exc:
        await finish(job_id, "failed", exc.code)
        return
    except Exception:
        await finish(job_id, "failed", "ai_execution_failed")
        return
    try:
        async with SessionLocal() as db:
            job = await db.get(MessagingJob, job_id)
            if not job:
                return
            # Same lock order as ingestion/revocation; never send to a
            # disconnected/reassigned identity.
            link = await db.scalar(
                select(MessagingLink).where(MessagingLink.id == job.link_id).with_for_update()
            )
            if not link:
                return
            job = await db.scalar(
                select(MessagingJob)
                .where(MessagingJob.id == job_id)
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            if not job or job.status != "processing":
                return
            if (
                not eligible(await db.get(User, link.user_id))
                or not configured(link.provider)
                or not window_open(link)
            ):
                job.status, job.error = "failed", "channel_unavailable"
            else:
                # Bounded network call while holding the link lock; disconnect
                # waits for in-flight delivery.
                try:
                    async with asyncio.timeout(15):
                        job.provider_message_id = await deliver(
                            client, link.provider, link.address, text
                        )
                    job.status = "sent"  # Provider accepted, not device delivery/read receipt.
                except DeliveryError as exc:
                    job.status, job.error = ("uncertain" if exc.uncertain else "failed"), exc.code
                except TimeoutError:
                    job.status, job.error = "uncertain", "delivery_timeout"
            await db.commit()
    except Exception:
        # A database or network failure after the provider request is ambiguous.
        await finish(job_id, "uncertain", "delivery_unconfirmed")


async def cleanup():
    async with SessionLocal() as db:
        await db.execute(delete(MessagingPair).where(MessagingPair.expires_at < now()))
        await db.execute(
            delete(MessagingJob).where(
                MessagingJob.status.in_(["sent", "failed", "uncertain"]),
                MessagingJob.created_at < now() - timedelta(days=30),
            )
        )
        await db.commit()


async def main():
    if not settings.MESSAGING_ENABLED:
        raise SystemExit("Messaging is disabled")
    # HTTPX INFO logs include Telegram's token-bearing URL.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    loop = asyncio.get_running_loop()
    next_cleanup = 0.0
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(10, connect=3), follow_redirects=False, trust_env=False
        ) as client:
            while True:
                try:
                    if loop.time() >= next_cleanup:
                        await cleanup()
                        next_cleanup = loop.time() + 3600
                    job_id = await claim()
                    if job_id:
                        await process(client, job_id)
                    else:
                        await asyncio.sleep(1)
                except Exception:
                    logger.error("Messaging worker operation failed; retrying loop")
                    await asyncio.sleep(5)
    finally:
        await engine.dispose()
        from backend.modules.ai.providers import close_ai_provider_http_clients  # noqa: PLC0415

        await close_ai_provider_http_clients()


if __name__ == "__main__":
    asyncio.run(main())
