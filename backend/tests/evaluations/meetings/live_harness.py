"""Opt-in live meeting-analysis evaluation harness.

Deterministic fixture evaluation is not a live-model accuracy claim. A release
run must provide a real provider-backed runner and record provider/model,
language, sample size, latency, cost and limitations.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass(frozen=True, slots=True)
class MeetingLiveCase:
    case_id: str
    language: str = "en"
    expected_decisions: dict[str, str] = field(default_factory=dict)
    expected_actions: dict[str, bool] = field(default_factory=dict)
    expected_evidence_ids: dict[str, tuple[str, ...]] = field(default_factory=dict)
    expect_ambiguous_review: bool = False


@dataclass(frozen=True, slots=True)
class MeetingLiveOutcome:
    case_id: str
    decisions: dict[str, str] = field(default_factory=dict)
    actions: dict[str, bool] = field(default_factory=dict)
    evidence_ids: dict[str, tuple[str, ...]] = field(default_factory=dict)
    evidence_valid: bool = True
    semantic_support: bool = True
    latency_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_micros: int | None = None


@dataclass(frozen=True, slots=True)
class MeetingLiveMetrics:
    total: int
    decision_precision: float
    decision_recall: float
    action_precision: float
    action_recall: float
    evidence_validity: float
    semantic_support_rate: float
    samples: tuple[MeetingLiveOutcome, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class MeetingReleaseThresholds:
    decision_precision: float = 0.95
    decision_recall: float = 0.95
    action_precision: float = 0.95
    action_recall: float = 0.90
    evidence_validity: float = 1.0
    semantic_support: float = 1.0


@dataclass(frozen=True, slots=True)
class MeetingReleaseGateResult:
    status: str
    metrics: MeetingLiveMetrics | None
    failures: tuple[str, ...] = ()
    reason: str | None = None


def score_meeting_outcomes(
    cases: Iterable[MeetingLiveCase], outcomes: Iterable[MeetingLiveOutcome]
) -> MeetingLiveMetrics:
    by_id = {outcome.case_id: outcome for outcome in outcomes}
    decision_expected = decision_hit = 0
    action_expected = action_hit = 0
    evidence_checks = evidence_hits = 0
    support_checks = support_hits = 0
    samples: list[MeetingLiveOutcome] = []
    total = 0
    for case in cases:
        total += 1
        outcome = by_id.get(case.case_id)
        if outcome is None:
            continue
        samples.append(outcome)
        for title, expected in case.expected_decisions.items():
            decision_expected += 1
            if outcome.decisions.get(title) == expected:
                decision_hit += 1
        for title, expected in case.expected_actions.items():
            action_expected += 1
            if outcome.actions.get(title) == expected:
                action_hit += 1
        for key in case.expected_evidence_ids:
            evidence_checks += 1
            if outcome.evidence_ids.get(key) == case.expected_evidence_ids[key]:
                evidence_hits += 1
        support_checks += 1
        if outcome.evidence_valid and outcome.semantic_support:
            support_hits += 1
    return MeetingLiveMetrics(
        total=total,
        decision_precision=decision_hit / decision_expected if decision_expected else 1.0,
        decision_recall=decision_hit / decision_expected if decision_expected else 1.0,
        action_precision=action_hit / action_expected if action_expected else 1.0,
        action_recall=action_hit / action_expected if action_expected else 1.0,
        evidence_validity=evidence_hits / evidence_checks if evidence_checks else 1.0,
        semantic_support_rate=support_hits / support_checks if support_checks else 1.0,
        samples=tuple(samples),
    )


def evaluate_meeting_release_gate(
    metrics: MeetingLiveMetrics,
    thresholds: MeetingReleaseThresholds | None = None,
) -> MeetingReleaseGateResult:
    thresholds = thresholds or MeetingReleaseThresholds()
    failures: list[str] = []
    if metrics.total < 1 or len(metrics.samples) != metrics.total:
        failures.append("incomplete_sample")
    if metrics.decision_precision < thresholds.decision_precision:
        failures.append("decision_precision")
    if metrics.decision_recall < thresholds.decision_recall:
        failures.append("decision_recall")
    if metrics.action_precision < thresholds.action_precision:
        failures.append("action_precision")
    if metrics.action_recall < thresholds.action_recall:
        failures.append("action_recall")
    if metrics.evidence_validity < thresholds.evidence_validity:
        failures.append("evidence_validity")
    if metrics.semantic_support_rate < thresholds.semantic_support:
        failures.append("semantic_support")
    return MeetingReleaseGateResult(
        status="passed" if not failures else "failed",
        metrics=metrics,
        failures=tuple(failures),
    )


def not_run_meeting_gate(reason: str) -> MeetingReleaseGateResult:
    return MeetingReleaseGateResult(status="not_run", metrics=None, reason=reason)


async def run_meeting_live_cases(
    cases: Iterable[MeetingLiveCase],
    runner: Callable[[MeetingLiveCase], Awaitable[MeetingLiveOutcome]],
) -> MeetingLiveMetrics:
    outcomes = [await runner(case) for case in cases]
    return score_meeting_outcomes(cases, outcomes)


def meeting_run_metadata(
    *, provider: str, model: str, sample_size: int, configuration: dict | None = None
) -> dict:
    return {
        "provider": provider,
        "model": model,
        "sample_size": sample_size,
        "started_at": datetime.now(UTC).isoformat(),
        "configuration": configuration or {},
    }
