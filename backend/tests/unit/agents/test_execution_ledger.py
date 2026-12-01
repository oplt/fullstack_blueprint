"""Durable execution ledger claims and replay semantics."""

from __future__ import annotations

from types import SimpleNamespace
from typing import ClassVar

import pytest
from backend.modules.agents import execution_ledger
from backend.modules.agents.contracts import (
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolExecutionResult,
    ToolSideEffect,
)
from backend.modules.agents.execution_ledger import (
    InMemoryToolExecutionLedger,
    PostgresExecutionLedger,
)


def definition(side_effect: ToolSideEffect = ToolSideEffect.DATA_MODIFYING) -> ToolDefinition:
    return ToolDefinition(identifier="test.write", side_effect=side_effect)


def context() -> ToolExecutionContext:
    return ToolExecutionContext(user_id="user-1", tenant_id="user-1", run_id="run-1")


def result(key: str = "key-1") -> ToolExecutionResult:
    return ToolExecutionResult(
        tool_identifier="test.write",
        tool_version=1,
        output={"ok": True},
        idempotency_key=key,
    )


@pytest.mark.asyncio
async def test_in_memory_ledger_returns_cached_write_and_repeats_reads():
    ledger = InMemoryToolExecutionLedger()
    calls = 0

    async def call(_bound):
        nonlocal calls
        calls += 1
        return result()

    first = await ledger.execute(
        idempotency_key="key-1",
        definition=definition(),
        context=context(),
        call=call,
    )
    second = await ledger.execute(
        idempotency_key="key-1",
        definition=definition(),
        context=context(),
        call=call,
    )
    assert first == second
    assert calls == 1

    await ledger.execute(
        idempotency_key="key-1",
        definition=definition(ToolSideEffect.READ_ONLY),
        context=context(),
        call=call,
        allow_replay=False,
    )
    assert calls == 2


class _FakeSession:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def flush(self) -> None:
        return None


class _FakeRepository:
    rows: ClassVar[dict[str, SimpleNamespace]] = {}
    audits: ClassVar[list[dict]] = []

    def __init__(self, _db) -> None:
        pass

    async def get_tool_execution_by_key(self, key: str, *, for_update=False):  # noqa: ARG002
        return self.rows.get(key)

    async def create_tool_execution(self, **kwargs):
        row = SimpleNamespace(
            **kwargs,
            output_json=None,
            error_message=None,
            completed_at=None,
        )
        self.rows[kwargs["idempotency_key"]] = row
        return row

    async def create_tool_call_if_absent(self, **kwargs) -> None:
        self.audits.append(kwargs)


@pytest.mark.asyncio
async def test_postgres_ledger_claims_once_and_binds_the_session(monkeypatch):
    _FakeRepository.rows = {}
    _FakeRepository.audits = []
    monkeypatch.setattr(execution_ledger, "SessionLocal", _FakeSession)
    monkeypatch.setattr(execution_ledger, "AiRepository", _FakeRepository)
    ledger = PostgresExecutionLedger(workflow_id="workflow-1", run_id="run-1")
    calls = 0
    bound_sessions: list[object] = []

    async def call(_bound):
        nonlocal calls
        calls += 1
        bound_sessions.append(_bound.db)
        return result()

    first = await ledger.execute(
        idempotency_key="key-1",
        definition=definition(),
        context=context(),
        call=call,
    )
    second = await ledger.execute(
        idempotency_key="key-1",
        definition=definition(),
        context=context(),
        call=call,
    )

    assert first.output == {"ok": True}
    assert second.idempotency_key == first.idempotency_key
    assert calls == 1
    assert isinstance(bound_sessions[0], _FakeSession)
    assert _FakeRepository.rows["key-1"].status == "completed"
    assert len(_FakeRepository.audits) == 1


@pytest.mark.asyncio
async def test_postgres_ledger_revalidates_reads_instead_of_replaying(monkeypatch):

    _FakeRepository.rows = {
        "key-1": SimpleNamespace(
            workflow_run_id="workflow-1",
            tool_identifier="test.write",
            tool_version=1,
            output_json={"stale": True},
            status="completed",
            attempts=1,
            idempotency_key="key-1",
            error_message=None,
            completed_at=None,
        )
    }
    _FakeRepository.audits = []
    monkeypatch.setattr(execution_ledger, "SessionLocal", _FakeSession)
    monkeypatch.setattr(execution_ledger, "AiRepository", _FakeRepository)
    calls = 0

    async def call(_bound):
        nonlocal calls
        calls += 1
        return result()

    updated = await PostgresExecutionLedger(workflow_id="workflow-1").execute(
        idempotency_key="key-1",
        definition=definition(ToolSideEffect.READ_ONLY),
        context=context(),
        call=call,
        allow_replay=False,
    )
    assert calls == 1
    assert updated.output == {"ok": True}


@pytest.mark.asyncio
async def test_postgres_ledger_rejects_an_unfinished_concurrent_claim(monkeypatch):
    _FakeRepository.rows = {
        "key-1": SimpleNamespace(
            workflow_run_id="workflow-1",
            tool_identifier="test.write",
            tool_version=1,
            output_json=None,
            status="executing",
            attempts=0,
            idempotency_key="key-1",
        )
    }
    _FakeRepository.audits = []
    monkeypatch.setattr(execution_ledger, "SessionLocal", _FakeSession)
    monkeypatch.setattr(execution_ledger, "AiRepository", _FakeRepository)

    async def call(_bound):
        return result()

    with pytest.raises(ToolExecutionDenied):
        await PostgresExecutionLedger(workflow_id="workflow-1").execute(
            idempotency_key="key-1",
            definition=definition(),
            context=context(),
            call=call,
        )


def test_postgres_ledger_requires_a_persisted_workflow():
    with pytest.raises(ToolExecutionDenied):
        PostgresExecutionLedger()._resolve_workflow_id()


def test_audit_never_copies_tool_output_even_with_full_policy():
    execution = result()
    execution.output = {"access_token": "secret", "nested": {"password": "private"}}
    execution.audit_metadata = {"audit_policy": "full", "side_effect": "data_modifying"}
    audit = execution_ledger._audit_result(execution)
    assert audit == {"side_effect": "data_modifying", "status": "completed"}


@pytest.mark.asyncio
async def test_cached_result_cannot_cross_workflows(monkeypatch):
    _FakeRepository.rows = {
        "key-1": SimpleNamespace(
            workflow_run_id="other-workflow",
            status="completed",
            output_json={"secret": "other tenant"},
            tool_identifier="test.write",
            tool_version=1,
            attempts=1,
            idempotency_key="key-1",
        )
    }
    monkeypatch.setattr(execution_ledger, "SessionLocal", _FakeSession)
    monkeypatch.setattr(execution_ledger, "AiRepository", _FakeRepository)
    with pytest.raises(ToolExecutionDenied):
        await PostgresExecutionLedger(workflow_id="workflow-1").get("key-1")
