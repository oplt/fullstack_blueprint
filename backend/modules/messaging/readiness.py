"""Shared, owner-scoped prompt readiness for the API and queue worker."""

import asyncio
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.processing_policy import endpoint_is_local, resolve_policy, use_policy
from backend.modules.ai.models import AiPromptTemplate, AiPromptVersion
from backend.modules.ai.prompts import template_variables
from backend.modules.ai.runs import AiRunService, ResolvedPrompt
from backend.modules.platform.service import PlatformConfigService

from .installations import legacy_account_conflict
from .policies import external_delivery_allowed

MAX_READINESS_OUTPUT_LENGTH = 200
# The probe expects exactly the fixed marker (case-insensitive, optional final
# punctuation). Prefix matches such as "Ready? No" are not accepted.
READINESS_MARKER_PATTERN = re.compile(r"(?:the\s+assistant\s+is\s+)?ready[.!]?", re.IGNORECASE)


def prompt_valid(version: AiPromptVersion) -> bool:
    return "user_message" in template_variables(
        version.user_prompt_template or ""
    ) and "user_message" not in template_variables(version.system_prompt or "")


async def _messaging_prompt_row(
    db: AsyncSession, user_id: str, *, version_id: str | None = None
) -> tuple[AiPromptTemplate, AiPromptVersion] | None:
    """Resolve the one exact owner-scoped prompt row used for readiness/execution.

    The template must be the owner's active ``messaging`` template and the
    version must still be published, text-only and backed by the configured
    local-compatible provider. When ``version_id`` is pinned, that exact
    version must still be the template's active version. A stale pin therefore
    fails closed instead of silently switching to a newer active version.
    """
    statement = (
        select(AiPromptTemplate, AiPromptVersion)
        .select_from(AiPromptTemplate)
        .join(AiPromptVersion, AiPromptTemplate.active_version_id == AiPromptVersion.id)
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
    if version_id is not None:
        statement = statement.where(AiPromptVersion.id == version_id)
    return (await db.execute(statement)).one_or_none()


async def messaging_prompt(
    db: AsyncSession, user_id: str, *, version_id: str | None = None
) -> AiPromptVersion | None:
    row = await _messaging_prompt_row(db, user_id, version_id=version_id)
    if row is None or not prompt_valid(row[1]):
        return None
    return row[1]


async def messaging_prompt_snapshot(
    db: AsyncSession, user_id: str, *, version_id: str | None = None
) -> ResolvedPrompt | None:
    """Return the immutable execution snapshot only when it is fully valid.

    Callers must execute this snapshot through ``run_resolved_prompt`` so the
    validated version cannot be replaced by a second, differently filtered
    lookup. ``version_id`` pins an existing job to the exact version it already
    used; a retired/unpublished pin returns ``None`` and must fail closed.
    """
    row = await _messaging_prompt_row(db, user_id, version_id=version_id)
    if row is None:
        return None
    template, version = row
    if not prompt_valid(version):
        return None
    return ResolvedPrompt.from_version(template, version)


async def readiness(db: AsyncSession, user_id: str) -> list[str]:
    reasons = []
    if not settings.MESSAGING_ENABLED:
        reasons.append("messaging_disabled")
    if not external_delivery_allowed():
        reasons.append("processing_policy_blocked")
    for provider in ("telegram", "whatsapp"):
        if await legacy_account_conflict(db, provider):
            reasons.append("legacy_account_conflict")
            break
    if not settings.AI_ENABLED or not endpoint_is_local(settings.AI_COMPATIBLE_BASE_URL):
        reasons.append("trusted_local_ai_required")
    metadata = await PlatformConfigService(db).get_platform_metadata()
    if "ai" not in metadata.enabled_modules:
        reasons.append("ai_module_disabled")
    row = await _messaging_prompt_row(db, user_id)
    if row is None:
        reasons.append("publish_active_messaging_prompt")
    elif not prompt_valid(row[1]):
        reasons.append("user_message_placeholder_required_in_user_role_only")
    return reasons


async def test_inference(db: AsyncSession, user) -> bool:
    """Explicit user action; never sends a phone message or discloses prompt contents."""
    if await readiness(db, user.id):
        raise HTTPException(409, "Assistant setup is incomplete")
    snapshot = await messaging_prompt_snapshot(db, user.id)
    if snapshot is None:
        raise HTTPException(409, "Assistant setup is incomplete")
    await db.commit()
    try:
        async with asyncio.timeout(min(30, settings.AI_REQUEST_TIMEOUT_SECONDS)):
            with use_policy(resolve_policy()):
                run = await AiRunService(db).run_resolved_prompt(
                    snapshot,
                    variables={"user_message": "Reply with Ready."},
                    retrieval_query=None,
                    document_ids=[],
                    top_k=1,
                    review_required=False,
                    commit=True,
                    origin="messaging_readiness_test",
                )
        output = (run.output_text or "").strip()
        # Require the complete bounded marker; do not accept a prefix that can be
        # followed by arbitrary prose or an error explanation.
        return (
            bool(output)
            and len(output) <= MAX_READINESS_OUTPUT_LENGTH
            and bool(READINESS_MARKER_PATTERN.fullmatch(output))
        )
    except Exception:
        await db.rollback()
        raise HTTPException(503, "Assistant inference test failed") from None
