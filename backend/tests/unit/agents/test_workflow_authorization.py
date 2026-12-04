from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.agents.workflow import AgentWorkflowService
from backend.modules.identity.organizations.repository import OrganizationsRepository
from fastapi import HTTPException


@pytest.mark.asyncio
async def test_downgraded_member_cannot_consume_existing_write_approval(monkeypatch):
    user = SimpleNamespace(id="owner", is_admin=True)
    workflow = SimpleNamespace(
        id="workflow",
        agent_definition_id="definition",
        state_json={
            "run_id": "run",
            "organization_id": "organization",
            "pending_tool_call": {"id": "call", "name": "projects.create_task", "arguments": {}},
            "approval": {
                "approval_id": "approval",
                "tool_identifier": "projects.create_task",
                "tool_version": 1,
                "parameters_hash": "digest",
                "tenant_id": user.id,
                "run_id": "run",
                "expires_at": "later",
            },
        },
    )
    approval = SimpleNamespace(
        id="approval",
        workflow_run_id=workflow.id,
        tenant_id=user.id,
        status="pending",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        tool_identifier="projects.create_task",
        tool_version=1,
        parameters_hash="digest",
        execution_context_hash="digest",
    )
    service = AgentWorkflowService(AsyncMock())
    monkeypatch.setattr(service, "get", AsyncMock(return_value=workflow))
    monkeypatch.setattr(
        OrganizationsRepository,
        "get_membership",
        AsyncMock(return_value=SimpleNamespace(role="member")),
    )
    service.repo = SimpleNamespace(
        get_tool_approval=AsyncMock(return_value=approval),
        get_agent_definition_for_user=AsyncMock(
            return_value=SimpleNamespace(
                tool_ids_json=["projects.create_task"],
            )
        ),
        approve_tool_approval=AsyncMock(return_value=False),
    )
    with pytest.raises(HTTPException) as error:
        await service.approve_and_resume(user, workflow.id, approval.id)
    assert error.value.status_code == 403
    service.repo.approve_tool_approval.assert_not_awaited()
