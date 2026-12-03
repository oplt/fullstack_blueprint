"""Offline memory ranking baseline; no provider credentials or network calls."""

from backend.tests.evaluations.memory.evaluation import evaluate_retrieval


def test_multilingual_memory_retrieval_baseline():
    report = evaluate_retrieval()
    assert report.cases == 5
    assert report.recall_at_5 == 1.0
    assert report.recall_at_10 == 1.0
    assert report.mrr == 1.0
    assert report.ndcg_at_10 == 1.0
