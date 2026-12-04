"""Shared, owner-scoped prompt readiness for the API and queue worker."""

import asyncio
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.processing_policy import endpoint_is_local
from backend.modules.ai.models import AiPromptTemplate, AiPromptVersion
from backend.modules.ai.prompts import template_variables
from backend.modules.ai.runs import AiRunService
from backend.modules.platform.service import PlatformConfigService

from .policies import external_delivery_allowed

MAX_READINESS_OUTPUT_LENGTH = 200


def prompt_valid(version: AiPromptVersion) -> bool:
    return "user_message" in template_variables(
        version.user_prompt_template or ""
    ) and "user_message" not in template_variables(version.system_prompt or "")


async def messaging_prompt(db: AsyncSession, user_id: str) -> AiPromptVersion | None:
    return await db.scalar(
        select(AiPromptVersion)
        .join(AiPromptTemplate, AiPromptTemplate.active_version_id == AiPromptVersion.id)
        .where(
            AiPromptTemplate.user_id == user_id,
            AiPromptTemplate.key == "messaging",
            AiPromptTemplate.is_active.is_(True),
            AiPromptVersion.is_published.is_(True),
            AiPromptVersion.prompt_template_id == AiPromptTemplate.id,
            AiPromptVersion.provider_key == "openai_compatible",
            AiPromptVersion.response_format == "text",
        )
    )


async def readiness(db: AsyncSession, user_id: str) -> list[str]:
    reasons = []
    if not settings.MESSAGING_ENABLED:
        reasons.append("messaging_disabled")
    if not external_delivery_allowed():
        reasons.append("processing_policy_blocked")
    if not settings.AI_ENABLED or not endpoint_is_local(settings.AI_COMPATIBLE_BASE_URL):
        reasons.append("trusted_local_ai_required")
    metadata = await PlatformConfigService(db).get_platform_metadata()
    if "ai" not in metadata.enabled_modules:
        reasons.append("ai_module_disabled")
    version = await messaging_prompt(db, user_id)
    if version is None:
        reasons.append("publish_active_messaging_prompt")
    elif not prompt_valid(version):
        reasons.append("user_message_placeholder_required_in_user_role_only")
    return reasons


async def test_inference(db: AsyncSession, user) -> bool:
    """Explicit user action; never sends a phone message or discloses prompt contents."""
    if await readiness(db, user.id):
        raise HTTPException(409, "Assistant setup is incomplete")
    version = await messaging_prompt(db, user.id)
    if version is None:
        raise HTTPException(409, "Assistant setup is incomplete")
    await db.commit()
    try:
        async with asyncio.timeout(min(30, settings.AI_REQUEST_TIMEOUT_SECONDS)):
            run = await AiRunService(db).run_prompt(
                user,
                prompt_template_key=None,
                prompt_version_id=version.id,
                variables={"user_message": "Reply with Ready."},
                retrieval_query=None,
                document_ids=[],
                top_k=1,
                review_required=False,
                commit=True,
                origin="messaging_readiness_test",
            )
        output = (run.output_text or "").strip()
        # Distinguish a reachable model from exact punctuation/format. Accept a
        # bounded response containing the readiness marker; reject long prose,
        # empty output and error text.
        return (
            bool(output)
            and len(output) <= MAX_READINESS_OUTPUT_LENGTH
            and bool(
                re.match(
                    r"^\W*(?:the\s+assistant\s+is\s+)?ready\b",
                    output,
                    re.IGNORECASE,
                )
            )
        )
    except Exception:
        await db.rollback()
        raise HTTPException(503, "Assistant inference test failed") from None
