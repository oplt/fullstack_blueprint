"""Chronological, evidence-aware reconciliation of meeting candidates."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable

from backend.modules.ai.contracts import (
    AiMessage,
    AiMessageRole,
    AiProviderRequest,
    AiProviderResponse,
)
from backend.modules.meetings.analysis_contracts import (
    CommitmentCandidate,
    DecisionCandidate,
    MeetingAnalysis,
)
from backend.modules.meetings.analysis_prompts import MEETING_RECONCILIATION_PROMPT
from backend.modules.meetings.evidence import validate_candidates
from backend.modules.meetings.relationships import apply_supersession

logger = logging.getLogger(__name__)


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", value.casefold())).strip()


def _stable_id(kind: str, title: str, evidence_ids: list[str]) -> str:
    payload = f"{kind}:{_normalize(title)}:{','.join(sorted(evidence_ids))}"
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _evidence_order(candidate, positions: dict[str, int]) -> int:
    ids = [positions.get(item, 1 << 30) for item in candidate.evidence_ids]
    return min(ids) if ids else 1 << 30


def _merge_evidence(candidates: list) -> list:
    seen: set[str] = set()
    merged = []
    for candidate in candidates:
        for item in candidate.evidence:
            if item.segment_id in seen:
                continue
            seen.add(item.segment_id)
            merged.append(item)
    return merged


def _conservative_status(group: list, latest: str, unresolved: str) -> str:
    statuses = {item.status for item in group}
    for terminal in ("cancelled", "rejected", "superseded"):
        if terminal in statuses:
            return terminal
    return latest if len(statuses) == 1 else unresolved


def _resolve_links(original, decisions, commitments) -> None:
    by_title = {_normalize(item.title): item for item in decisions}
    aliases = {
        item.candidate_id: by_title[_normalize(item.title)].candidate_id
        for item in original.decisions
        if item.candidate_id
    }
    by_id = {item.candidate_id: item for item in decisions}
    for decision in decisions:
        decision.supersedes = [aliases.get(ref, ref) for ref in decision.supersedes]
        if any(ref not in by_id or ref == decision.candidate_id for ref in decision.supersedes):
            decision.status = "unresolved"
    apply_supersession(decisions)
    for commitment in commitments:
        commitment.related_decision_ids = [
            aliases.get(ref, ref) for ref in commitment.related_decision_ids
        ]
        if commitment.status in {"accepted", "suggested"} and any(
            ref not in by_id or by_id[ref].status != "confirmed"
            for ref in commitment.related_decision_ids
        ):
            commitment.status = "uncertain"


def reconcile_analysis(analysis: MeetingAnalysis, positions: dict[str, int]) -> MeetingAnalysis:
    """Deterministic first pass: dedupe, order and keep the latest status."""

    decisions: dict[str, list[DecisionCandidate]] = {}
    for decision in analysis.decisions:
        decisions.setdefault(_normalize(decision.title), []).append(decision)
    reconciled_decisions: list[DecisionCandidate] = []
    for group in decisions.values():
        group.sort(key=lambda item: _evidence_order(item, positions))
        latest = group[-1]
        evidence = _merge_evidence(group)
        reconciled_decisions.append(
            latest.model_copy(
                update={
                    "candidate_id": _stable_id(
                        "decision", latest.title, [item.segment_id for item in evidence]
                    ),
                    "evidence": evidence,
                    "status": _conservative_status(group, latest.status, "unresolved"),
                }
            )
        )

    commitments: dict[tuple[str, str], list[CommitmentCandidate]] = {}
    for commitment in analysis.commitments:
        key = (_normalize(commitment.title), _normalize(commitment.assignee_mention or ""))
        commitments.setdefault(key, []).append(commitment)
    reconciled_commitments: list[CommitmentCandidate] = []
    for group in commitments.values():
        group.sort(key=lambda item: _evidence_order(item, positions))
        latest = group[-1]
        evidence = _merge_evidence(group)
        reconciled_commitments.append(
            latest.model_copy(
                update={
                    "candidate_id": _stable_id(
                        "commitment", latest.title, [item.segment_id for item in evidence]
                    ),
                    "evidence": evidence,
                    "status": _conservative_status(group, latest.status, "uncertain"),
                }
            )
        )

    _resolve_links(analysis, reconciled_decisions, reconciled_commitments)
    reconciled_decisions.sort(key=lambda item: _evidence_order(item, positions))
    reconciled_commitments.sort(key=lambda item: _evidence_order(item, positions))
    return MeetingAnalysis(
        summary=analysis.summary,
        topics=list(dict.fromkeys(analysis.topics)),
        decisions=reconciled_decisions,
        commitments=reconciled_commitments,
        open_questions=list(dict.fromkeys(analysis.open_questions)),
        risks=list(dict.fromkeys(analysis.risks)),
    )


def _response_json(response: AiProviderResponse) -> dict:
    if response.output_json is not None:
        return response.output_json
    return json.loads(response.output_text)


def _reconciliation_request(analysis, segments, model, provider_key, max_output_tokens):
    ids = {
        ref.segment_id
        for item in [*analysis.decisions, *analysis.commitments]
        for ref in item.evidence
    }
    payload = {
        "analysis": analysis.model_dump(mode="json"),
        "canonical_evidence": [segment for segment in segments if str(segment["id"]) in ids],
    }
    return AiProviderRequest(
        model=model,
        messages=[
            AiMessage(role=AiMessageRole.SYSTEM, content=MEETING_RECONCILIATION_PROMPT),
            AiMessage(role=AiMessageRole.USER, content=json.dumps(payload, ensure_ascii=False)),
        ],
        response_format="json",
        structured_schema=MeetingAnalysis.model_json_schema(),
        max_output_tokens=max_output_tokens,
        metadata={"provider_key": provider_key},
    )


def _request_size(request, count_tokens):
    return count_tokens(
        json.dumps(
            {
                "messages": [item.model_dump(mode="json") for item in request.messages],
                "schema": request.structured_schema,
            },
            ensure_ascii=False,
        )
    )


def _preserve_missing_candidates(result: MeetingAnalysis, analysis: MeetingAnalysis) -> None:
    # An omission is not proof of rejection or cancellation. Keep missing
    # candidates as review-only history instead of silently losing them.
    for field, status in (("decisions", "unresolved"), ("commitments", "uncertain")):
        present = {_normalize(item.title) for item in getattr(result, field)}
        for item in getattr(analysis, field):
            if _normalize(item.title) not in present:
                getattr(result, field).append(
                    item.model_copy(
                        update={
                            "status": item.status
                            if item.status in {"rejected", "superseded", "cancelled"}
                            else status
                        }
                    )
                )


async def reconcile_with_model(  # noqa: PLR0913
    *,
    gateway,
    model: str,
    provider_key: str,
    analysis: MeetingAnalysis,
    positions: dict[str, int],
    count_tokens: Callable[[str], int],
    max_tokens: int,
    max_output_tokens: int,
    segments: list[dict] | None = None,
) -> MeetingAnalysis:
    """Refine deterministic reconciliation with an LLM, batching when needed."""

    segments = segments or []
    request = _reconciliation_request(analysis, segments, model, provider_key, max_output_tokens)
    payload_size = _request_size(request, count_tokens)
    if payload_size <= max_tokens:
        response = await gateway.generate(request)
        result = MeetingAnalysis.model_validate(_response_json(response))
        if segments:
            validate_candidates([*result.decisions, *result.commitments], segments)
        elif any(
            ref.segment_id not in positions
            for item in [*result.decisions, *result.commitments]
            for ref in item.evidence
        ):
            raise ValueError("Unknown reconciliation evidence")
        _preserve_missing_candidates(result, analysis)
        if not result.summary:
            result.summary = analysis.summary
        if not result.topics:
            result.topics = analysis.topics
        if not result.open_questions:
            result.open_questions = analysis.open_questions
        if not result.risks:
            result.risks = analysis.risks
        return reconcile_analysis(result, positions)

    if len(analysis.decisions) <= 1 and len(analysis.commitments) <= 1:
        # A single oversized candidate cannot be partitioned further without
        # silently dropping evidence. Fail explicitly; the caller retains review-only history.
        raise ValueError("Reconciliation input cannot fit the model budget")

    decisions = analysis.decisions
    commitments = analysis.commitments
    midpoint_d = max(1, len(decisions) // 2)
    midpoint_c = max(1, len(commitments) // 2)
    left = await reconcile_with_model(
        gateway=gateway,
        model=model,
        provider_key=provider_key,
        analysis=MeetingAnalysis(
            summary=analysis.summary,
            decisions=decisions[:midpoint_d],
            commitments=commitments[:midpoint_c],
            open_questions=analysis.open_questions,
            risks=analysis.risks,
            topics=analysis.topics,
        ),
        positions=positions,
        count_tokens=count_tokens,
        max_tokens=max_tokens,
        max_output_tokens=max_output_tokens,
        segments=segments,
    )
    right = await reconcile_with_model(
        gateway=gateway,
        model=model,
        provider_key=provider_key,
        analysis=MeetingAnalysis(
            summary=analysis.summary,
            decisions=decisions[midpoint_d:],
            commitments=commitments[midpoint_c:],
            open_questions=[],
            risks=[],
        ),
        positions=positions,
        count_tokens=count_tokens,
        max_tokens=max_tokens,
        max_output_tokens=max_output_tokens,
        segments=segments,
    )
    merged = MeetingAnalysis(
        summary=analysis.summary,
        decisions=[*left.decisions, *right.decisions],
        commitments=[*left.commitments, *right.commitments],
        open_questions=list(dict.fromkeys([*left.open_questions, *right.open_questions])),
        risks=list(dict.fromkeys([*left.risks, *right.risks])),
        topics=list(dict.fromkeys([*left.topics, *right.topics])),
    )
    merged_request = _reconciliation_request(
        merged, segments, model, provider_key, max_output_tokens
    )
    if _request_size(merged_request, count_tokens) >= payload_size:
        raise ValueError("Reconciliation did not reduce the input within budget")
    return await reconcile_with_model(
        gateway=gateway,
        model=model,
        provider_key=provider_key,
        analysis=merged,
        positions=positions,
        count_tokens=count_tokens,
        max_tokens=max_tokens,
        max_output_tokens=max_output_tokens,
        segments=segments,
    )
