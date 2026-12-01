"""Deterministic meeting reconciliation and eligibility evaluation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from backend.modules.meetings.action_resolution import resolve_deadline
from backend.modules.meetings.analysis_contracts import (
    CommitmentCandidate,
    DecisionCandidate,
    EvidenceRef,
    MeetingAnalysis,
)
from backend.modules.meetings.reconciliation import reconcile_analysis

CASES = Path(__file__).with_name("cases.json")


def _normalize(value: str) -> str:
    return " ".join(value.casefold().replace(".", " ").split())


@dataclass(frozen=True)
class MeetingEvaluationMetrics:
    total: int
    decision_status_accuracy: float
    action_eligibility_accuracy: float
    evidence_validity: float
    deadline_review_accuracy: float


def load_cases() -> list[dict]:
    return json.loads(CASES.read_text())["cases"]


def evaluate_meetings() -> MeetingEvaluationMetrics:  # noqa: C901, PLR0912
    cases = load_cases()
    decision_checks = decision_passes = 0
    action_checks = action_passes = 0
    evidence_checks = evidence_passes = 0
    deadline_checks = deadline_passes = 0
    for case in cases:
        decisions = [
            DecisionCandidate(
                title=item["title"],
                status=item["status"],
                evidence=[EvidenceRef(segment_id=sid) for sid in item["evidence"]],
            )
            for item in case.get("decisions", [])
        ]
        commitments = [
            CommitmentCandidate(
                title=item["title"],
                status=item["status"],
                due_date_mention=item.get("due_date_mention"),
                evidence=[EvidenceRef(segment_id=sid) for sid in item["evidence"]],
            )
            for item in case.get("commitments", [])
        ]
        analysis = MeetingAnalysis(
            summary="Fixture meeting",
            decisions=decisions,
            commitments=commitments,
        )
        evidence_ids: set[str] = set()
        for candidate in [*decisions, *commitments]:
            evidence_ids.update(ref.segment_id for ref in candidate.evidence)
        positions = {segment_id: index for index, segment_id in enumerate(sorted(evidence_ids))}
        reconciled = reconcile_analysis(analysis, positions)

        expected_decisions = case.get("expected", {}).get("decisions", {})
        for decision in reconciled.decisions:
            key = _normalize(decision.title)
            if key in expected_decisions:
                decision_checks += 1
                if decision.status == expected_decisions[key]:
                    decision_passes += 1
        expected_actions = case.get("expected", {}).get("action_eligible", {})
        for commitment in reconciled.commitments:
            key = _normalize(commitment.title)
            if key in expected_actions:
                action_checks += 1
                eligible = commitment.status in {"accepted", "suggested"}
                if eligible == expected_actions[key]:
                    action_passes += 1
        for item in [*decisions, *commitments]:
            evidence_checks += 1
            if all(ref.segment_id in positions for ref in item.evidence):
                evidence_passes += 1
        if case.get("expected", {}).get("deadline_unresolved"):
            for commitment in commitments:
                deadline_checks += 1
                resolved = resolve_deadline(
                    due_date_mention=commitment.due_date_mention,
                    meeting_date=date(2026, 12, 1),
                )
                if resolved.due_date is None and resolved.requires_review:
                    deadline_passes += 1
    return MeetingEvaluationMetrics(
        total=len(cases),
        decision_status_accuracy=(decision_passes / decision_checks if decision_checks else 1.0),
        action_eligibility_accuracy=(action_passes / action_checks if action_checks else 1.0),
        evidence_validity=evidence_passes / evidence_checks if evidence_checks else 1.0,
        deadline_review_accuracy=(deadline_passes / deadline_checks if deadline_checks else 1.0),
    )
