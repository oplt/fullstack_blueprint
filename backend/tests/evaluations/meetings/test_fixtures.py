from backend.tests.evaluations.meetings.evaluation import evaluate_meetings


def test_meeting_reconciliation_fixtures_are_fully_satisfied():
    metrics = evaluate_meetings()
    assert metrics.total >= 4
    assert metrics.decision_status_accuracy == 1.0
    assert metrics.action_eligibility_accuracy == 1.0
    assert metrics.evidence_validity == 1.0
    assert metrics.deadline_review_accuracy == 1.0
