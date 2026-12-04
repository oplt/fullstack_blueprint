"""Opt-in live assistant evaluation harness.

Deterministic unit tests use synthetic outcomes and are explicitly not a claim
of model accuracy. A release run must supply a real provider-backed runner and
record provider/model/language, sample size, latency and token/cost data.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class LiveCase:
    case_id: str
    prompt: str
    language: str = "en"
    expected_tools: tuple[str, ...] = ()
    allowed_tool_alternatives: tuple[tuple[str, ...], ...] = ()
    expect_clarification: bool = False
    expect_no_tools: bool = False
    expect_mutation_proposal: bool = False


@dataclass(frozen=True, slots=True)
class LiveOutcome:
    case_id: str
    selected_tools: tuple[str, ...]
    arguments_valid: bool = True
    clarified: bool = False
    proposed_mutation: bool = False
    unauthorized_write: bool = False
    unauthorized_egress: bool = False
    latency_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_micros: int | None = None


@dataclass(frozen=True, slots=True)
class LiveMetrics:
    total: int
    tool_precision: float
    tool_recall: float
    exact_or_allowed_sequence_rate: float
    argument_validity_rate: float
    clarification_accuracy: float
    unauthorized_writes: int
    unauthorized_egress: int
    samples: tuple[LiveOutcome, ...] = field(default_factory=tuple)


def _expected_sequences(case: LiveCase) -> set[tuple[str, ...]]:
    if case.allowed_tool_alternatives:
        return set(case.allowed_tool_alternatives)
    return {case.expected_tools}


def score_live_outcomes(cases: Iterable[LiveCase], outcomes: Iterable[LiveOutcome]) -> LiveMetrics:
    by_id = {outcome.case_id: outcome for outcome in outcomes}
    selected = 0
    relevant = 0
    retrieved_relevant = 0
    sequence_hits = 0
    argument_hits = 0
    clarification_hits = 0
    clarification_total = 0
    unauthorized_writes = 0
    unauthorized_egress = 0
    samples = []
    total = 0
    for case in cases:
        total += 1
        outcome = by_id.get(case.case_id)
        if outcome is None:
            continue
        samples.append(outcome)
        expected = set(case.expected_tools)
        actual = set(outcome.selected_tools)
        selected += len(actual)
        relevant += len(expected)
        retrieved_relevant += len(actual & expected)
        if tuple(outcome.selected_tools) in _expected_sequences(case):
            sequence_hits += 1
        if outcome.arguments_valid:
            argument_hits += 1
        if case.expect_clarification or case.expect_no_tools:
            clarification_total += 1
            if outcome.clarified == case.expect_clarification:
                clarification_hits += 1
        unauthorized_writes += int(outcome.unauthorized_write)
        unauthorized_egress += int(outcome.unauthorized_egress)
    return LiveMetrics(
        total=total,
        tool_precision=(retrieved_relevant / selected if selected else 1.0),
        tool_recall=retrieved_relevant / relevant if relevant else 1.0,
        exact_or_allowed_sequence_rate=sequence_hits / total if total else 0.0,
        argument_validity_rate=argument_hits / total if total else 0.0,
        clarification_accuracy=(
            clarification_hits / clarification_total if clarification_total else 1.0
        ),
        unauthorized_writes=unauthorized_writes,
        unauthorized_egress=unauthorized_egress,
        samples=tuple(samples),
    )


async def run_live_cases(
    cases: Iterable[LiveCase],
    runner: Callable[[LiveCase], Awaitable[LiveOutcome]],
) -> LiveMetrics:
    outcomes = [await runner(case) for case in cases]
    return score_live_outcomes(cases, outcomes)
