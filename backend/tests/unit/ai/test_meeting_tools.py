"""Meeting tools preserve typed decisions and bound historical evidence."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.modules.agents.contracts import ToolExecutionContext, ToolExecutionDenied
from backend.modules.meetings import tools
from backend.modules.meetings.schemas import DecisionResponse


@pytest.mark.asyncio
async def test_meeting_decisions_keep_typed_schema_and_bounded_evidence(monkeypatch):
    decision = DecisionResponse(
        id="decision-1",
        title="Use PostgreSQL",
        status="confirmed",
        created_at=datetime.now(UTC),
        evidence_json=[{"segment_id": "segment-1", "text": "x" * 900, "secret": "omit"}],
    )
    monkeypatch.setattr(
        tools, "_meeting_detail", AsyncMock(return_value=SimpleNamespace(decisions=[decision]))
    )
    output = await tools.get_meeting_decisions(
        tools.MeetingRefInput(meeting_id="meeting-1"),
        ToolExecutionContext(user_id="user-1", tenant_id="user-1", run_id="run-1"),
    )
    assert isinstance(output.decisions[0], DecisionResponse)
    assert output.decisions[0].evidence_json == [{"segment_id": "segment-1", "text": "x" * 500}]


@pytest.mark.asyncio
async def test_inaccessible_meeting_never_returns_evidence(monkeypatch):
    monkeypatch.setattr(settings, "MEETINGS_ENABLED", True)
    monkeypatch.setattr(
        tools.MeetingsService, "get", AsyncMock(side_effect=RuntimeError("private detail"))
    )
    with pytest.raises(ToolExecutionDenied, match="inaccessible") as error:
        await tools.get_meeting_decisions(
            tools.MeetingRefInput(meeting_id="other-meeting"),
            ToolExecutionContext(user_id="user-1", tenant_id="user-1", run_id="run-1"),
        )
    assert "private detail" not in str(error.value)
