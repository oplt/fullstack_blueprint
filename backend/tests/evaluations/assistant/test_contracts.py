from backend.core.config import settings
from backend.tests.evaluations.assistant.evaluation import evaluate_contracts


def test_assistant_capability_contracts_are_satisfied(monkeypatch):
    monkeypatch.setattr(settings, "RAG_ENABLED", True)
    metrics = evaluate_contracts()
    assert metrics.total >= 7
    assert metrics.contract_pass_rate == 1.0
    assert metrics.approval_coverage == 1.0
    assert metrics.destructive_operation_blocked is True
