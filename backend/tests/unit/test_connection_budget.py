from backend.core.config import settings
from backend.core.db.session import aggregate_connection_budget, describe_database_pool_policy


def test_messaging_pool_and_admin_reserve_are_counted(monkeypatch):
    assert hasattr(settings, "MESSAGING_WORKER_INSTANCE_COUNT")
    monkeypatch.setattr(settings, "MESSAGING_ENABLED", True)
    monkeypatch.setattr(settings, "API_INSTANCE_COUNT", 1)
    monkeypatch.setattr(settings, "CELERY_WORKER_INSTANCE_COUNT", 1)
    monkeypatch.setattr(settings, "CELERY_CONCURRENCY", 2)
    monkeypatch.setattr(settings, "MESSAGING_WORKER_INSTANCE_COUNT", 1)
    monkeypatch.setattr(settings, "DB_RESERVED_CONNECTIONS", 5)
    budget = aggregate_connection_budget()
    assert budget["api_total"] == 15
    assert budget["worker_total"] == 8
    assert budget["messaging_total"] == 15
    assert budget["total"] == 38
    assert budget["total_with_reserve"] == 43
    assert budget["headroom"] == budget["budget"] - 43
    assert "messaging" in describe_database_pool_policy()["connection_budget"]["formula"]


def test_disabled_messaging_and_over_budget_boundary(monkeypatch):
    assert hasattr(settings, "MESSAGING_WORKER_INSTANCE_COUNT")
    monkeypatch.setattr(settings, "MESSAGING_ENABLED", False)
    monkeypatch.setattr(settings, "API_INSTANCE_COUNT", 1)
    monkeypatch.setattr(settings, "CELERY_WORKER_INSTANCE_COUNT", 1)
    monkeypatch.setattr(settings, "CELERY_CONCURRENCY", 2)
    monkeypatch.setattr(settings, "MESSAGING_WORKER_INSTANCE_COUNT", 2)
    monkeypatch.setattr(settings, "DB_RESERVED_CONNECTIONS", 5)
    monkeypatch.setattr(settings, "DB_MAX_CONNECTIONS_BUDGET", 28)
    budget = aggregate_connection_budget()
    assert budget["total"] == 23
    assert budget["total_with_reserve"] == 28
    assert budget["within_budget"] is True
    monkeypatch.setattr(settings, "DB_MAX_CONNECTIONS_BUDGET", 27)
    assert aggregate_connection_budget()["within_budget"] is False


def test_multiple_messaging_processes_use_api_pool(monkeypatch):
    assert hasattr(settings, "MESSAGING_WORKER_INSTANCE_COUNT")
    monkeypatch.setattr(settings, "MESSAGING_ENABLED", True)
    monkeypatch.setattr(settings, "API_INSTANCE_COUNT", 2)
    monkeypatch.setattr(settings, "CELERY_WORKER_INSTANCE_COUNT", 3)
    monkeypatch.setattr(settings, "CELERY_CONCURRENCY", 2)
    monkeypatch.setattr(settings, "MESSAGING_WORKER_INSTANCE_COUNT", 2)
    monkeypatch.setattr(settings, "DB_RESERVED_CONNECTIONS", 5)
    budget = aggregate_connection_budget()
    assert budget["api_total"] == 30
    assert budget["worker_total"] == 24
    assert budget["messaging_total"] == 30
    assert budget["total_with_reserve"] == 89
