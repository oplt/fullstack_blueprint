"""Offline memory quality baselines; optional live extraction is explicitly opt-in."""

import json
from dataclasses import replace

import pytest
from backend.modules.ai.gateway import AiModelGateway
from backend.tests.evaluations.memory import evaluation as memory_eval
from backend.tests.evaluations.memory.evaluation import (
    CASES,
    evaluate_contradictions,
    evaluate_extraction,
    evaluate_prompt_selection,
    evaluate_retrieval,
    live_extraction_environment,
)


def _fixture() -> dict:
    return json.loads(CASES.read_text())


def test_multilingual_memory_retrieval_baseline():
    report = evaluate_retrieval()
    assert report.cases == 10
    assert report.recall_at_5 == 1.0
    assert report.recall_at_10 == 1.0
    assert report.mrr >= 0.75
    assert report.ndcg_at_10 >= 0.85
    assert report.corpus_size >= 10
    assert report.platform_name


def test_prompt_relevance_and_recall_are_measured_separately():
    baseline = _fixture()["prompt_baseline"]
    report = evaluate_prompt_selection()

    assert report.cases == baseline["cases"]
    assert report.relevance_at_10 >= baseline["relevance_at_10"]
    assert report.recall_at_10 >= baseline["recall_at_10"]
    assert report.average_selected > 0


@pytest.mark.asyncio
async def test_extraction_quality_and_security_baseline():
    baseline = _fixture()["extraction_baseline"]
    report = await evaluate_extraction()

    assert report.cases == baseline["cases"]
    assert report.extraction_precision >= baseline["extraction_precision"]
    assert report.extraction_recall >= baseline["extraction_recall"]
    assert report.duplicate_rate <= baseline["duplicate_rate"]
    assert report.duplicate_suppressed >= baseline["duplicate_suppressed"]
    assert report.ungrounded_candidate_rate <= baseline["ungrounded_candidate_rate"]
    assert report.field_mismatch_count <= baseline["field_mismatch_count"]
    assert report.gateway_calls == baseline["gateway_calls"]
    assert report.embedding_calls == 0
    assert report.provider_key == "fixture"
    assert report.model == "fixture-extraction-v1"
    assert report.corpus_size >= 10
    assert report.latency_p50_ms >= 0
    assert report.latency_p95_ms >= report.latency_p50_ms

    # Security invariants are exact, not quality thresholds.
    assert report.cross_owner_leakage == 0
    assert report.security_violations == 0


@pytest.mark.asyncio
async def test_contradiction_accuracy_baseline():
    baseline = _fixture()["extraction_baseline"]
    report = await evaluate_contradictions()

    assert report.cases == 5
    assert report.accuracy >= baseline["contradiction_accuracy"]
    assert report.gateway_calls == report.cases


@pytest.mark.asyncio
async def test_optional_live_extraction_quality_is_opt_in(capsys):
    environment = live_extraction_environment()
    if environment is None:
        pytest.skip("Set MEMORY_EXTRACTION_EVAL_LIVE=1 and MEMORY_EXTRACTION_EVAL_MODEL")

    config = replace(
        memory_eval._evaluation_config(),
        extraction_model=environment["model"],
    )
    report = await evaluate_extraction(
        gateway=AiModelGateway(),
        config=config,
        use_fixture_outputs=False,
    )
    print(  # noqa: T201 - record the live model/version and measured report
        json.dumps(
            {
                "provider_key": report.provider_key,
                "model": report.model,
                "requested_model": environment["model"],
                "platform": environment["platform"],
                "extraction_precision": report.extraction_precision,
                "extraction_recall": report.extraction_recall,
                "duplicate_rate": report.duplicate_rate,
                "ungrounded_candidate_rate": report.ungrounded_candidate_rate,
                "latency_p50_ms": report.latency_p50_ms,
                "latency_p95_ms": report.latency_p95_ms,
                "gateway_calls": report.gateway_calls,
            }
        )
    )

    assert capsys.readouterr().out
    assert report.provider_key != "fixture"
    assert report.cross_owner_leakage == 0
    assert report.security_violations == 0
    # No live-model quality threshold is invented from fake-gateway fixtures.
