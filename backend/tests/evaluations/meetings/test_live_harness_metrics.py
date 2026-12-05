"""Synthetic meeting live-harness scoring; not an accuracy claim."""

from backend.tests.evaluations.meetings.live_harness import (
    MeetingLiveCase,
    MeetingLiveOutcome,
    evaluate_meeting_release_gate,
    not_run_meeting_gate,
    score_meeting_outcomes,
)


def test_meeting_release_gate_scores_safety_and_accuracy():
    cases = [
        MeetingLiveCase(
            case_id="ship",
            expected_decisions={"Ship on Friday": "confirmed"},
            expected_actions={"Fix migration": True},
            expected_evidence_ids={"Fix migration": ("seg-2",)},
        )
    ]
    outcomes = [
        MeetingLiveOutcome(
            case_id="ship",
            decisions={"Ship on Friday": "confirmed"},
            actions={"Fix migration": True},
            evidence_ids={"Fix migration": ("seg-2",)},
            evidence_valid=True,
            semantic_support=True,
        )
    ]
    metrics = score_meeting_outcomes(cases, outcomes)
    assert metrics.decision_precision == 1.0
    assert metrics.action_recall == 1.0
    assert evaluate_meeting_release_gate(metrics).status == "passed"
    assert not_run_meeting_gate("no provider").status == "not_run"
