"""PostgreSQL execution ledger claims and transaction binding."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.modules.agents import execution_ledger
from backend.modules.agents.contracts import (
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionResult,
    ToolSideEffect,
)
from backend.modules.agents.execution_ledger import PostgresExecutionLedger
from backend.modules.ai.models import AiConversation, AiToolExecution, AiWorkflowRun
from backend.modules.identity.models import User
from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


async def _seed(sessions):
    user_id = uuid4().hex
    async with sessions() as db:
        db.add(User(id=user_id, email=f"{user_id}@example.test", password_hash=user_id))
        await db.flush()
        workflow = AiWorkflowRun(
            user_id=user_id,
            tenant_id=user_id,
            status="running",
            state_json={},
            checkpoint_json={},
            idempotency_key=f"test:{user_id}",
        )
        db.add(workflow)
        await db.commit()
        await db.refresh(workflow)
        return user_id, workflow.id


@pytest.mark.asyncio
async def test_ledger_commits_domain_change_with_execution_record(migrated_db, monkeypatch):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(execution_ledger, "SessionLocal", sessions)
    try:
        user_id, workflow_id = await _seed(sessions)
        ledger = PostgresExecutionLedger(workflow_id=workflow_id)
        calls = 0

        async def create_conversation(bound):
            nonlocal calls
            calls += 1
            conversation = AiConversation(
                user_id=user_id,
                tenant_id=user_id,
                title="atomic",
                metadata_json={},
            )
            bound.db.add(conversation)
            await bound.db.flush()
            return ToolExecutionResult(
                tool_identifier="test.conversation",
                tool_version=1,
                output={"id": conversation.id},
                idempotency_key="key-atomic",
            )

        definition = ToolDefinition(
            identifier="test.conversation",
            side_effect=ToolSideEffect.DATA_MODIFYING,
        )
        context = ToolExecutionContext(
            user_id=user_id,
            tenant_id=user_id,
            run_id="run-1",
        )
        first = await ledger.execute(
            idempotency_key="key-atomic",
            definition=definition,
            context=context,
            call=create_conversation,
        )
        second = await ledger.execute(
            idempotency_key="key-atomic",
            definition=definition,
            context=context,
            call=create_conversation,
        )
        assert calls == 1
        assert first.output == second.output

        async with sessions() as db:
            conversations = await db.scalar(
                select(func.count())
                .select_from(AiConversation)
                .where(AiConversation.user_id == user_id)
            )
            execution = await db.scalar(
                select(AiToolExecution).where(AiToolExecution.idempotency_key == "key-atomic")
            )
        assert conversations == 1
        assert execution is not None
        assert execution.status == "completed"
        assert execution.workflow_run_id == workflow_id
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ledger_rolls_back_domain_change_on_failure(migrated_db, monkeypatch):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(execution_ledger, "SessionLocal", sessions)
    try:
        user_id, workflow_id = await _seed(sessions)
        ledger = PostgresExecutionLedger(workflow_id=workflow_id)

        async def fail_after_write(bound):
            bound.db.add(
                AiConversation(
                    user_id=user_id,
                    tenant_id=user_id,
                    title="rolled back",
                    metadata_json={},
                )
            )
            await bound.db.flush()
            raise RuntimeError("boom")

        definition = ToolDefinition(
            identifier="test.failure",
            side_effect=ToolSideEffect.DATA_MODIFYING,
        )
        context = ToolExecutionContext(
            user_id=user_id,
            tenant_id=user_id,
            run_id="run-1",
        )
        with pytest.raises(RuntimeError):
            await ledger.execute(
                idempotency_key="key-failure",
                definition=definition,
                context=context,
                call=fail_after_write,
            )

        async with sessions() as db:
            conversations = await db.scalar(
                select(func.count())
                .select_from(AiConversation)
                .where(AiConversation.user_id == user_id)
            )
            execution = await db.scalar(
                select(AiToolExecution).where(AiToolExecution.idempotency_key == "key-failure")
            )
        assert conversations == 0
        assert execution is not None
        assert execution.status == "failed"
        assert execution.completed_at is not None
        assert execution.completed_at <= datetime.now(UTC)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_failed", [False, True])
async def test_concurrent_workers_execute_once(migrated_db, monkeypatch, retry_failed):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(execution_ledger, "SessionLocal", sessions)
    try:
        user_id, workflow_id = await _seed(sessions)
        if retry_failed:
            async with sessions() as db:
                db.add(
                    AiToolExecution(
                        workflow_run_id=workflow_id,
                        tool_identifier="test.concurrent",
                        tool_version=1,
                        input_hash="concurrent",
                        idempotency_key="concurrent",
                        side_effect="data_modifying",
                        status="failed",
                        attempts=1,
                        input_json={},
                    )
                )
                await db.commit()
        calls = 0

        async def write(bound):
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.1)
            bound.db.add(
                AiConversation(user_id=user_id, tenant_id=user_id, title="once", metadata_json={})
            )
            return ToolExecutionResult(
                tool_identifier="test.concurrent",
                tool_version=1,
                output={"ok": True},
                idempotency_key="concurrent",
            )

        async def execute():
            return await PostgresExecutionLedger(workflow_id=workflow_id).execute(
                idempotency_key="concurrent",
                definition=ToolDefinition(identifier="test.concurrent"),
                context=ToolExecutionContext(user_id=user_id, tenant_id=user_id, run_id="run"),
                call=write,
            )

        results = await asyncio.gather(execute(), execute())
        assert calls == 1
        assert results[0].output == results[1].output
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_cancellation_rolls_back_and_restart_can_execute(migrated_db, monkeypatch):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(execution_ledger, "SessionLocal", sessions)
    try:
        user_id, workflow_id = await _seed(sessions)
        context = ToolExecutionContext(user_id=user_id, tenant_id=user_id, run_id="run")
        definition = ToolDefinition(identifier="test.cancel")

        async def write(bound):
            bound.db.add(
                AiConversation(
                    user_id=user_id, tenant_id=user_id, title="restart", metadata_json={}
                )
            )
            await bound.db.flush()
            return ToolExecutionResult(
                tool_identifier="test.cancel",
                tool_version=1,
                output={"ok": True},
                idempotency_key="cancel",
            )

        async def cancel_after_write(bound):
            await write(bound)
            raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await PostgresExecutionLedger(workflow_id=workflow_id).execute(
                idempotency_key="cancel",
                definition=definition,
                context=context,
                call=cancel_after_write,
            )
        async with sessions() as db:
            assert (
                await db.scalar(
                    select(func.count())
                    .select_from(AiConversation)
                    .where(AiConversation.user_id == user_id)
                )
                == 0
            )
        for _ in range(2):
            await PostgresExecutionLedger(workflow_id=workflow_id).execute(
                idempotency_key="cancel",
                definition=definition,
                context=context,
                call=write,
            )
        async with sessions() as db:
            assert (
                await db.scalar(
                    select(func.count())
                    .select_from(AiConversation)
                    .where(AiConversation.user_id == user_id)
                )
                == 1
            )
    finally:
        await engine.dispose()
