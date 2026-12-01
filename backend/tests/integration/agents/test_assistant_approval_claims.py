"""Concurrent assistant approval consumption against disposable PostgreSQL."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.modules.agents.contracts import AgentRunState, ToolApprovalRequest
from backend.modules.agents.workflow import _state_to_json
from backend.modules.ai import approval_service
from backend.modules.ai.models import AiToolApproval, AiWorkflowRun
from backend.modules.identity.models import User
from fastapi import HTTPException
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.mark.asyncio
async def test_concurrent_approval_claims_have_one_winner(migrated_db, monkeypatch):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(approval_service, "SessionLocal", sessions)
    monkeypatch.setattr(settings, "PROJECTS_ENABLED", True)
    user_id, workflow_id, approval_id = (uuid4().hex for _ in range(3))
    expiry = datetime.now(UTC) + timedelta(minutes=5)
    state = AgentRunState(
        run_id="run-claims",
        status="awaiting_approval",
        approval=ToolApprovalRequest(
            approval_id=approval_id,
            tool_identifier="projects.create_task",
            tool_version=1,
            parameters_hash="hash",
            tenant_id=user_id,
            run_id="run-claims",
            expires_at=expiry.isoformat(),
        ),
    )
    payload = _state_to_json(state)
    payload["assistant_config"] = {
        "conversation_id": "conversation",
        "processing_policy": "local_only",
    }
    try:
        async with sessions() as db:
            db.add(User(id=user_id, email=f"{user_id}@example.test", password_hash=user_id))
            await db.flush()
            db.add(
                AiWorkflowRun(
                    id=workflow_id,
                    user_id=user_id,
                    tenant_id=user_id,
                    status="awaiting_approval",
                    state_json=payload,
                    checkpoint_json={},
                    idempotency_key="assistant:run-claims",
                )
            )
            await db.flush()
            db.add(
                AiToolApproval(
                    id=approval_id,
                    workflow_run_id=workflow_id,
                    tool_identifier="projects.create_task",
                    tool_version=1,
                    parameters_hash="hash",
                    tenant_id=user_id,
                    execution_context_hash="hash",
                    status="pending",
                    expires_at=expiry,
                )
            )
            await db.commit()

        # An authenticated different user cannot consume the same approval.
        with pytest.raises(HTTPException) as error:
            await approval_service._claim_decision(
                run_id="run-claims",
                approval_id=approval_id,
                user=SimpleNamespace(id="other-user"),
                approved=True,
            )
        assert error.value.status_code == 404

        async def claim():
            return await approval_service._claim_decision(
                run_id="run-claims",
                approval_id=approval_id,
                user=SimpleNamespace(id=user_id),
                approved=True,
            )

        outcomes = await asyncio.gather(claim(), claim(), return_exceptions=True)
        assert sum(isinstance(outcome, approval_service._ApprovedRun) for outcome in outcomes) == 1
        failures = [outcome for outcome in outcomes if isinstance(outcome, HTTPException)]
        assert len(failures) == 1
        assert failures[0].status_code == 409
        async with sessions() as db:
            assert (await db.get(AiToolApproval, approval_id)).status == "executing"
            assert (await db.get(AiWorkflowRun, workflow_id)).status == "running"
    finally:
        await engine.dispose()
