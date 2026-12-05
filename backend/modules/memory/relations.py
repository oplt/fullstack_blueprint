"""Bounded semantic relation proposals through the application's AI gateway."""

from __future__ import annotations

import asyncio
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.modules.ai.contracts import AiMessage, AiMessageRole, AiProviderRequest
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.consolidation import ConsolidationDecision, requested_expiry
from backend.modules.memory.domain import ConsolidationOperation, MemoryCandidate, MemoryItem
from backend.modules.memory.extraction import GenerationGateway
from backend.modules.memory.policies import contains_secret
from backend.modules.memory.prompts import MEMORY_CONSOLIDATION_PROMPT

MAX_RELATIONS = 8
MAX_INPUT_CHARS = 12_000
MAX_CONTENT_CHARS = 2000


class FactIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    subject: str = Field(min_length=1, max_length=160)
    predicate: str = Field(min_length=1, max_length=160)
    value: str = Field(min_length=1, max_length=500)
    qualifiers: list[str] = Field(max_length=8)
    quote: str = Field(min_length=1, max_length=2000)


class RelationAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    existing_id: str = Field(min_length=1, max_length=128)
    relation: Literal["equivalent", "extends", "contradicts", "unrelated", "uncertain"]
    candidate: FactIdentity
    existing: FactIdentity


class RelationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assessments: list[RelationAssessment] = Field(max_length=MAX_RELATIONS)


async def _structured_result[Output: BaseModel](
    request: AiProviderRequest,
    gateway: GenerationGateway,
    schema: type[Output],
) -> Output | None:
    try:
        async with asyncio.timeout(request.timeout_seconds):
            response = await gateway.generate(request)
    except Exception:
        # Provider exception text can contain private content. Never log it.
        return None
    if response.provider_key == "local":
        return None
    try:
        return (
            schema.model_validate(response.output_json)
            if response.output_json is not None
            else schema.model_validate_json(response.output_text)
        )
    except (ValidationError, ValueError):
        return None


async def identify_candidate(
    candidate: MemoryCandidate,
    *,
    gateway: GenerationGateway,
    config: MemoryConfig,
) -> dict | None:
    """Canonicalize for candidate lookup only; this never establishes truth."""
    if candidate.inferred or candidate.requires_confirmation or contains_secret(candidate.content):
        return None
    request = AiProviderRequest(
        model=config.extraction_model or "",
        messages=[
            AiMessage(
                role=AiMessageRole.SYSTEM,
                content=MEMORY_CONSOLIDATION_PROMPT
                + "\nFor this single fact return its canonical identity only. "
                "Use concise English canonical labels across languages. "
                "Do not discard negation, object, attribution or qualifications.",
            ),
            AiMessage(role=AiMessageRole.USER, content=json.dumps({"fact": candidate.content})),
        ],
        response_format="json",
        structured_schema=FactIdentity.model_json_schema(),
        temperature=0,
        max_output_tokens=600,
        timeout_seconds=config.extraction_timeout_seconds,
        metadata={
            "module": "memory",
            "operation": "consolidation_identity",
            "prompt_version": "relations-v1",
        },
    )
    identity = await _structured_result(request, gateway, FactIdentity)
    if (
        identity is None
        or identity.quote not in candidate.content
        or contains_secret(identity.model_dump_json())
    ):
        return None
    return identity.model_dump()


def _scope(item: MemoryItem) -> tuple:
    meta = item.metadata
    return (meta.user_id, meta.memory_level, meta.agent_id, meta.run_id, meta.project_id)


def _overlaps(candidate: MemoryCandidate, item: MemoryItem) -> bool:
    return not (
        (
            candidate.expires_at
            and item.metadata.valid_from
            and candidate.expires_at <= item.metadata.valid_from
        )
        or (
            item.metadata.expires_at
            and candidate.valid_from
            and item.metadata.expires_at <= candidate.valid_from
        )
    )


def _same_identity(left: FactIdentity, right: FactIdentity) -> bool:
    return (
        left.subject.casefold() == right.subject.casefold()
        and left.predicate.casefold() == right.predicate.casefold()
        and {value.casefold() for value in left.qualifiers}
        == {value.casefold() for value in right.qualifiers}
    )


def _validated_relations(output: RelationOutput, candidate: MemoryCandidate, pool: dict):
    relations = []
    ids = [assessment.existing_id for assessment in output.assessments]
    if len(ids) != len(set(ids)):
        return []
    for assessment in output.assessments:
        old = pool.get(assessment.existing_id)
        if (
            old is None
            or not _overlaps(candidate, old)
            or assessment.candidate.quote not in candidate.content
            or assessment.existing.quote not in old.content
            or not _same_identity(assessment.candidate, assessment.existing)
            or contains_secret(assessment.model_dump_json())
        ):
            continue
        if assessment.relation in {"unrelated", "uncertain"}:
            continue
        if assessment.relation == "equivalent" and (
            assessment.candidate.value.casefold() != assessment.existing.value.casefold()
            or candidate.valid_from != old.metadata.valid_from
            or candidate.expires_at != requested_expiry(old.metadata)
        ):
            continue
        relations.append(assessment.model_dump())
    return relations


async def classify_relations(
    candidate: MemoryCandidate,
    existing: list[MemoryItem],
    *,
    gateway: GenerationGateway | None = None,
    config: MemoryConfig | None = None,
) -> ConsolidationDecision:
    """Fail additive; a model can annotate conflicts but cannot supersede records."""
    additive = ConsolidationDecision(ConsolidationOperation.ADD, reason="unverified_relation")
    if (
        not existing
        or contains_secret(candidate.content)
        or len(candidate.content) > MAX_CONTENT_CHARS
    ):
        return additive
    if len({_scope(item) for item in existing}) != 1:
        return additive
    pool: dict[str, MemoryItem] = {}
    size = len(candidate.content)
    for item in existing:
        if (
            len(pool) >= MAX_RELATIONS
            or len(item.content) > MAX_CONTENT_CHARS
            or size + len(item.content) > MAX_INPUT_CHARS
            or contains_secret(item.content)
        ):
            continue
        pool[item.id] = item
        size += len(item.content)
    if not pool:
        return additive
    resolved = config or MemoryConfig.from_settings()
    if gateway is None:
        from backend.modules.ai.gateway import AiModelGateway  # noqa: PLC0415

        gateway = AiModelGateway()
    request = AiProviderRequest(
        model=resolved.extraction_model or "",
        messages=[
            AiMessage(role=AiMessageRole.SYSTEM, content=MEMORY_CONSOLIDATION_PROMPT),
            AiMessage(
                role=AiMessageRole.USER,
                content=json.dumps(
                    {
                        "candidate": candidate.content,
                        "existing": [
                            {"id": item.id, "content": item.content} for item in pool.values()
                        ],
                    },
                    ensure_ascii=False,
                ),
            ),
        ],
        response_format="json",
        structured_schema=RelationOutput.model_json_schema(),
        temperature=0,
        max_output_tokens=2400,
        timeout_seconds=resolved.extraction_timeout_seconds,
        metadata={
            "module": "memory",
            "operation": "consolidation",
            "prompt_version": "relations-v1",
        },
    )
    output = await _structured_result(request, gateway, RelationOutput)
    if output is None:
        return ConsolidationDecision(ConsolidationOperation.ADD, reason="relation_unknown")
    relations = _validated_relations(output, candidate, pool)
    equivalents = [r for r in relations if r["relation"] == "equivalent"]
    if equivalents and len(equivalents) == len(relations):
        return ConsolidationDecision(
            ConsolidationOperation.NONE,
            existing_id=equivalents[0]["existing_id"],
            reason="semantic_equivalent",
            relations=tuple(relations),
        )
    return ConsolidationDecision(
        ConsolidationOperation.ADD,
        reason="semantic_relations" if relations else "unverified_relation",
        relations=tuple(relations),
    )
