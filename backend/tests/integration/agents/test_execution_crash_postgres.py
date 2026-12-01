"""A worker process dying inside a native write leaves no partial effect."""

import asyncio
import os
import sys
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
from backend.modules.ai.models import AiConversation, AiToolExecution, AiWorkflowRun
from backend.modules.identity.models import User
from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

CRASHING_WORKER = """
import asyncio
import os
import sys
from backend.modules.agents.execution_ledger import PostgresExecutionLedger
from backend.modules.agents.contracts import ToolDefinition, ToolExecutionContext
from backend.modules.ai.models import AiConversation
from backend.modules.identity.models import User

async def main():
    user_id, workflow_id = sys.argv[1:]
    async def crash(bound):
        bound.db.add(AiConversation(
            user_id=user_id, tenant_id=user_id, title='crash', metadata_json={}))
        await bound.db.flush()
        os._exit(73)
    await PostgresExecutionLedger(workflow_id=workflow_id).execute(
        idempotency_key='crash-key', definition=ToolDefinition(identifier='test.crash'),
        context=ToolExecutionContext(user_id=user_id, tenant_id=user_id, run_id='run'), call=crash)
asyncio.run(main())
"""


@pytest.mark.asyncio
async def test_worker_crash_rolls_back_before_restart(migrated_db, monkeypatch):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(execution_ledger, "SessionLocal", sessions)
    user_id, workflow_id = uuid4().hex, uuid4().hex
    try:
        async with sessions() as db:
            db.add(User(id=user_id, email=f"{user_id}@example.test", password_hash=user_id))
            await db.flush()
            db.add(
                AiWorkflowRun(
                    id=workflow_id,
                    user_id=user_id,
                    tenant_id=user_id,
                    status="running",
                    state_json={},
                    checkpoint_json={},
                    idempotency_key="crash-workflow",
                )
            )
            await db.commit()
        worker = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            CRASHING_WORKER,
            user_id,
            workflow_id,
            env={**os.environ, "DATABASE_URL": settings.DATABASE_URL},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _stdout, stderr = await asyncio.wait_for(worker.communicate(), timeout=20)
        except BaseException:
            worker.kill()
            await worker.wait()
            raise
        assert worker.returncode == 73, stderr.decode()
        async with sessions() as db:
            assert await db.scalar(select(func.count()).select_from(AiConversation)) == 0
            assert await db.scalar(select(func.count()).select_from(AiToolExecution)) == 0

        async def write(bound):
            bound.db.add(
                AiConversation(
                    user_id=user_id, tenant_id=user_id, title="restarted", metadata_json={}
                )
            )
            return ToolExecutionResult(
                tool_identifier="test.crash",
                tool_version=1,
                output={"ok": True},
                idempotency_key="crash-key",
            )

        for _ in range(2):
            await PostgresExecutionLedger(workflow_id=workflow_id).execute(
                idempotency_key="crash-key",
                definition=ToolDefinition(identifier="test.crash"),
                context=ToolExecutionContext(user_id=user_id, tenant_id=user_id, run_id="run"),
                call=write,
            )
        async with sessions() as db:
            assert await db.scalar(select(func.count()).select_from(AiConversation)) == 1
            assert await db.scalar(select(func.count()).select_from(AiToolExecution)) == 1
    finally:
        await engine.dispose()
