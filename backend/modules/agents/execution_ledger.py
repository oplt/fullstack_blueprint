"""Durable, at-most-once execution ledgers for agent tools.

The in-memory ledger is suitable for tests and single-process diagnostics. The
PostgreSQL ledger is the production path for the interactive assistant: it
claims an idempotency key before a handler runs, binds the handler to the same
database transaction when the tool supports it, and records the terminal
outcome. A concurrent replay of the same key can never execute twice.

Mutating native handlers that participate in the bound transaction (``context.db``)
must not commit internally. Their domain change and the execution record then
commit atomically. External writes remain disabled until outbound dispatch and
outcome reconciliation exist.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy.exc import IntegrityError

from backend.core.db.session import SessionLocal
from backend.modules.agents.contracts import (
    ToolApprovalRequired,
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolExecutionResult,
    ToolSideEffect,
    require_supported_execution,
)
from backend.modules.ai.repository import AiRepository

logger = logging.getLogger(__name__)


class ToolExecutionLedger(Protocol):
    """Common async ledger contract used by :class:`AgentRuntime`."""

    async def get(self, idempotency_key: str) -> ToolExecutionResult | None: ...

    async def put(self, result: ToolExecutionResult) -> None: ...

    async def execute(
        self,
        *,
        idempotency_key: str,
        definition: ToolDefinition,
        context: ToolExecutionContext,
        call: Callable[[ToolExecutionContext], Awaitable[ToolExecutionResult]],
        attempt: int = 1,
        allow_replay: bool = True,
    ) -> ToolExecutionResult: ...


class InMemoryToolExecutionLedger:
    def __init__(self) -> None:
        self._results: dict[str, ToolExecutionResult] = {}

    async def get(self, idempotency_key: str) -> ToolExecutionResult | None:
        return self._results.get(idempotency_key)

    async def put(self, result: ToolExecutionResult) -> None:
        self._results[result.idempotency_key] = result

    async def execute(
        self,
        *,
        idempotency_key: str,
        definition: ToolDefinition,
        context: ToolExecutionContext,
        call: Callable[[ToolExecutionContext], Awaitable[ToolExecutionResult]],
        attempt: int = 1,
        allow_replay: bool = True,
    ) -> ToolExecutionResult:
        require_supported_execution(definition)
        if allow_replay:
            cached = await self.get(idempotency_key)
            if cached is not None:
                return cached
        result = await call(context)
        result.attempts = attempt
        await self.put(result)
        return result


def _result_from_row(row) -> ToolExecutionResult:
    return ToolExecutionResult(
        tool_identifier=row.tool_identifier,
        tool_version=row.tool_version,
        output=row.output_json,
        idempotency_key=row.idempotency_key,
        attempts=row.attempts,
    )


def _audit_arguments(result: ToolExecutionResult) -> dict[str, Any]:
    return {
        "parameters_hash": result.audit_metadata.get("parameters_hash"),
        "tool_version": result.tool_version,
        "attempts": result.attempts,
    }


def _audit_result(result: ToolExecutionResult) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "side_effect": result.audit_metadata.get("side_effect"),
        "status": "completed",
    }
    return payload


class PostgresExecutionLedger:
    """PostgreSQL-backed execution ledger with an atomic claim per key."""

    def __init__(
        self,
        *,
        workflow_id: str | None = None,
        workflow_id_provider: Callable[[], str | None] | None = None,
        run_id: str | None = None,
        approval_id: str | None = None,
    ) -> None:
        self._workflow_id = workflow_id
        self._workflow_id_provider = workflow_id_provider
        self.run_id = run_id
        self.approval_id = approval_id
        self._audited: set[str] = set()

    def _resolve_workflow_id(self) -> str:
        workflow_id = (
            self._workflow_id_provider()
            if self._workflow_id_provider is not None
            else self._workflow_id
        )
        if not workflow_id:
            raise ToolExecutionDenied("Execution workflow has not been persisted")
        return workflow_id

    @property
    def workflow_id(self) -> str:
        return self._resolve_workflow_id()

    async def get(self, idempotency_key: str) -> ToolExecutionResult | None:
        async with SessionLocal() as db:
            row = await self._get_execution(AiRepository(db), idempotency_key)
            if row is None or row.status != "completed" or row.output_json is None:
                return None
            return _result_from_row(row)

    async def _get_execution(self, repo, key: str, *, for_update: bool = False):
        row = await repo.get_tool_execution_by_key(key, for_update=for_update)
        if row is not None and row.workflow_run_id != self._resolve_workflow_id():
            raise ToolExecutionDenied("Execution record belongs to a different workflow")
        return row

    async def put(self, result: ToolExecutionResult) -> None:
        workflow_id = self._resolve_workflow_id()
        async with SessionLocal() as db:
            repo = AiRepository(db)
            row = await self._get_execution(repo, result.idempotency_key)
            if row is None:
                await repo.create_tool_execution(
                    workflow_run_id=workflow_id,
                    tool_identifier=result.tool_identifier,
                    tool_version=result.tool_version,
                    input_hash=_parameters_hash(result),
                    idempotency_key=result.idempotency_key,
                    side_effect=_side_effect(result),
                    approval_id=self.approval_id,
                    status="completed",
                    attempts=result.attempts,
                    input_json={},
                    output_json=result.output,
                    completed_at=datetime.now(UTC),
                )
            await db.commit()

    async def record(
        self,
        result: ToolExecutionResult,
        context: ToolExecutionContext,  # noqa: ARG002
    ) -> None:
        """Write the assistant audit row when execution did not already do so."""

        if self.run_id is None or result.idempotency_key in self._audited:
            return
        async with SessionLocal() as db:
            await self._write_audit(db, result)
            await db.commit()
            self._audited.add(result.idempotency_key)

    async def execute(  # noqa: PLR0915
        self,
        *,
        idempotency_key: str,
        definition: ToolDefinition,
        context: ToolExecutionContext,
        call: Callable[[ToolExecutionContext], Awaitable[ToolExecutionResult]],
        attempt: int = 1,
        allow_replay: bool = True,
    ) -> ToolExecutionResult:
        require_supported_execution(definition)
        workflow_id = self._resolve_workflow_id()
        async with SessionLocal() as db:
            repo = AiRepository(db)
            existing = await self._get_execution(repo, idempotency_key, for_update=True)
            if existing is not None:
                if (
                    allow_replay
                    and existing.status == "completed"
                    and existing.output_json is not None
                ):
                    return _result_from_row(existing)
                if existing.status == "failed" or (
                    existing.status == "completed" and not allow_replay
                ):
                    # Read tools revalidate resources on every invocation, and
                    # a failed write never committed a domain change.
                    existing.status = "executing"
                    existing.attempts = 0
                    existing.error_message = None
                    existing.completed_at = None
                    await db.flush()
                    row = existing
                else:
                    raise ToolExecutionDenied(
                        "This operation is already executing or its outcome is unknown"
                    )
            else:
                try:
                    row = await repo.create_tool_execution(
                        workflow_run_id=workflow_id,
                        tool_identifier=definition.identifier,
                        tool_version=definition.version,
                        input_hash=idempotency_key,
                        idempotency_key=idempotency_key,
                        side_effect=definition.side_effect.value,
                        approval_id=self.approval_id,
                        status="executing",
                        attempts=0,
                        input_json={},
                    )
                    await db.flush()
                except IntegrityError:
                    # A competing worker claimed the same key first.
                    await db.rollback()
                    existing = await self._get_execution(repo, idempotency_key)
                    if allow_replay and existing is not None and existing.status == "completed":
                        return _result_from_row(existing)
                    raise ToolExecutionDenied(
                        "This operation is already executing or its outcome is unknown"
                    ) from None

            bound = context.model_copy(update={"db": db})
            try:
                result = await call(bound)
            except (ToolApprovalRequired, ToolExecutionDenied):
                # Control-flow denials did not mutate domain state. Keep the
                # key claimable for a later approval or permission change.
                await db.rollback()
                raise
            except Exception:
                # Roll back the claim together with any uncommitted domain
                # change, then persist a sanitized failure record separately.
                await db.rollback()
                await self._record_failure(
                    workflow_id=workflow_id,
                    idempotency_key=idempotency_key,
                    definition=definition,
                    context=context,
                )
                raise

            result.attempts = attempt
            row.status = "completed"
            row.input_hash = _parameters_hash(result) or idempotency_key
            row.attempts = attempt
            row.output_json = result.output
            row.receipt_json = result.audit_metadata.get("receipt")
            row.completed_at = datetime.now(UTC)
            await self._write_audit(db, result)
            try:
                await db.commit()
            except Exception:
                await db.rollback()
                await self._record_failure(
                    workflow_id=workflow_id,
                    idempotency_key=idempotency_key,
                    definition=definition,
                    context=context,
                )
                raise
            self._audited.add(result.idempotency_key)
            return result

    async def _record_failure(
        self,
        *,
        workflow_id: str,
        idempotency_key: str,
        definition: ToolDefinition,
        context: ToolExecutionContext,  # noqa: ARG002
    ) -> None:
        try:
            async with SessionLocal() as db:
                repo = AiRepository(db)
                existing = await self._get_execution(repo, idempotency_key)
                if existing is None:
                    await repo.create_tool_execution(
                        workflow_run_id=workflow_id,
                        tool_identifier=definition.identifier,
                        tool_version=definition.version,
                        input_hash=idempotency_key,
                        idempotency_key=idempotency_key,
                        side_effect=definition.side_effect.value,
                        approval_id=self.approval_id,
                        status="failed",
                        attempts=1,
                        input_json={},
                        error_message="Tool execution failed",
                        completed_at=datetime.now(UTC),
                    )
                    await db.commit()
        except Exception:
            # Failure auditing must never mask the original tool error.
            logger.exception("Could not persist failed tool execution record")

    async def _write_audit(self, db, result: ToolExecutionResult) -> None:
        if self.run_id is None:
            return
        await AiRepository(db).create_tool_call_if_absent(
            run_id=self.run_id,
            tool_name=result.tool_identifier,
            arguments_json=_audit_arguments(result),
            result_json=_audit_result(result),
            status="completed",
            idempotency_key=result.idempotency_key,
            completed_at=datetime.now(UTC),
        )


def _parameters_hash(result: ToolExecutionResult) -> str | None:
    value = result.audit_metadata.get("parameters_hash")
    return str(value) if value else None


def _side_effect(result: ToolExecutionResult) -> str:
    value = result.audit_metadata.get("side_effect")
    return str(value) if value else ToolSideEffect.DATA_MODIFYING.value
