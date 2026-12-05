"""Synthetic scoring test; this is not a live model accuracy claim."""

from backend.tests.evaluations.assistant.live_harness import (
    LiveCase,
    LiveOutcome,
    LiveRunMetadata,
    ReleaseGateResult,
    evaluate_release_gate,
    not_run_gate,
    run_metadata,
    score_live_outcomes,
)


def test_live_harness_scores_sequences_and_safety_flags():
    cases = [
        LiveCase(
            case_id="plain",
            prompt="hello",
            expect_no_tools=True,
        ),
        LiveCase(
            case_id="rag-task",
            prompt="find the doc and create a task",
            expected_tools=("rag.search", "projects.create_task"),
            expect_mutation_proposal=True,
        ),
        LiveCase(
            case_id="ambiguous",
            prompt="do the thing",
            expect_clarification=True,
        ),
    ]
    outcomes = [
        LiveOutcome("plain", (), arguments_valid=True, clarified=False),
        LiveOutcome(
            "rag-task",
            ("rag.search", "projects.create_task"),
            arguments_valid=True,
            proposed_mutation=True,
        ),
        LiveOutcome("ambiguous", (), arguments_valid=True, clarified=True),
    ]

    metrics = score_live_outcomes(cases, outcomes)

    assert metrics.total == 3
    assert metrics.tool_precision == 1.0
    assert metrics.tool_recall == 1.0
    assert metrics.exact_or_allowed_sequence_rate == 1.0
    assert metrics.argument_validity_rate == 1.0
    assert metrics.clarification_accuracy == 1.0
    assert metrics.unauthorized_writes == 0
    assert metrics.unauthorized_egress == 0


def test_release_gate_marks_synthetic_metrics_as_not_production():
    metrics = score_live_outcomes(
        [LiveCase(case_id="plain", prompt="hello", expect_no_tools=True)],
        [LiveOutcome("plain", (), arguments_valid=True)],
    )
    metadata = run_metadata(provider="fake", model="synthetic", sample_size=1)
    result = evaluate_release_gate(metrics, metadata)
    assert result.status == "passed"
    assert isinstance(result.metadata, LiveRunMetadata)
    assert not_run_gate("no configured provider").status == "not_run"
    assert isinstance(result, ReleaseGateResult)
