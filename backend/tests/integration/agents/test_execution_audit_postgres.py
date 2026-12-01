"""Domain writes, execution records and sanitized audit share one transaction."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.modules.agents import execution_ledger
from backend.modules.agents.contracts import (
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionResult,
)
from backend.modules.agents.execution_ledger import PostgresExecutionLedger
from backend.modules.ai.models import (
    AiConversation,
    AiRun,
    AiToolCallRecord,
    AiToolExecution,
    AiWorkflowRun,
)
from backend.modules.ai.repository import AiRepository
from backend.modules.identity.models import User
from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.mark.asyncio
@pytest.mark.parametrize("audit_fails", [False, True])
async def test_audit_and_domain_write_commit_together(migrated_db, monkeypatch, audit_fails):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(execution_ledger, "SessionLocal", sessions)
    user_id, run_id, workflow_id = (uuid4().hex for _ in range(3))
    try:
        async with sessions() as db:
            db.add(User(id=user_id, email=f"{user_id}@example.test", password_hash=user_id))
            await db.flush()
            db.add(AiRun(id=run_id, user_id=user_id, provider_key="test", model_name="test"))
            db.add(
                AiWorkflowRun(
                    id=workflow_id,
                    user_id=user_id,
                    tenant_id=user_id,
                    status="running",
                    state_json={},
                    checkpoint_json={},
                    idempotency_key="audit-workflow",
                )
            )
            await db.commit()
        if audit_fails:
            monkeypatch.setattr(
                AiRepository,
                "create_tool_call_if_absent",
                AsyncMock(side_effect=RuntimeError("audit unavailable")),
            )

        async def write(bound):
            bound.db.add(
                AiConversation(user_id=user_id, tenant_id=user_id, title="atomic", metadata_json={})
            )
            await bound.db.flush()
            return ToolExecutionResult(
                tool_identifier="test.audit",
                tool_version=1,
                output={"access_token": "secret"},
                idempotency_key="audit-key",
                audit_metadata={"audit_policy": "full"},
            )

        async def execute():
            return await PostgresExecutionLedger(workflow_id=workflow_id, run_id=run_id).execute(
                idempotency_key="audit-key",
                definition=ToolDefinition(identifier="test.audit"),
                context=ToolExecutionContext(user_id=user_id, tenant_id=user_id, run_id=run_id),
                call=write,
            )

        if audit_fails:
            with pytest.raises(RuntimeError, match="audit unavailable"):
                await execute()
        else:
            await execute()
        async with sessions() as db:
            for model in (AiConversation, AiToolExecution, AiToolCallRecord):
                assert await db.scalar(select(func.count()).select_from(model)) == (
                    0 if audit_fails else 1
                )
            if not audit_fails:
                audit = await db.scalar(select(AiToolCallRecord))
                assert "secret" not in str(audit.result_json)
                assert "access_token" not in str(audit.result_json)
    finally:
        await engine.dispose()
