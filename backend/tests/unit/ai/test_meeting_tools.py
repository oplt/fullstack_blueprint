"""Meeting tools preserve typed decisions and bound historical evidence."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.core.processing_policy import PolicyViolation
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
    detail = SimpleNamespace(
        id="meeting-1",
        title="Planning",
        recording_id="recording-1",
        summary="Summary",
        decisions=[decision],
    )
    transcript = {
        "transcript_id": "transcript-1",
        "transcript_version": 3,
        "recording_id": "recording-1",
        "segments": [
            {
                "id": "segment-1",
                "start_ms": 100,
                "end_ms": 900,
                "text": "We will use PostgreSQL.",
            }
        ],
    }
    monkeypatch.setattr(
        tools,
        "_meeting_detail",
        AsyncMock(return_value=(detail, transcript)),
    )
    output = await tools.get_meeting_decisions(
        tools.MeetingRefInput(meeting_id="meeting-1"),
        ToolExecutionContext(user_id="user-1", tenant_id="user-1", run_id="run-1"),
    )
    assert isinstance(output.decisions[0], DecisionResponse)
    assert output.decisions[0].evidence_json == [{"segment_id": "segment-1", "text": "x" * 500}]
    assert output.sources[0]["transcriptVersion"] == 3
    assert output.sources[0]["segmentId"] == "segment-1"
    assert output.sources[0]["startMs"] == 100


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


@pytest.mark.asyncio
async def test_meeting_egress_uses_resource_and_org_policy(monkeypatch):
    detail = SimpleNamespace(recording_id="recording-1")
    recording = SimpleNamespace(retention="private", metadata_json={})
    db = SimpleNamespace()
    monkeypatch.setattr(
        tools,
        "resolve_for_organization",
        AsyncMock(
            return_value=__import__(
                "backend.core.processing_policy", fromlist=["ProcessingPolicy"]
            ).ProcessingPolicy.LOCAL_ONLY
        ),
    )
    monkeypatch.setattr(
        tools.SpeechRepository,
        "get_recording",
        AsyncMock(return_value=recording),
    )
    monkeypatch.setattr(
        tools,
        "ensure_text_allowed",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(PolicyViolation("remote text", _args[0])),
    )
    context = ToolExecutionContext(
        user_id="user-1",
        tenant_id="user-1",
        organization_id="org-1",
        run_id="run-1",
        provider_key="openai_compatible",
    )
    with pytest.raises(PolicyViolation):
        await tools._ensure_meeting_egress(db, detail, context)


@pytest.mark.asyncio
async def test_meeting_search_uses_server_side_finalized_filter(monkeypatch):
    monkeypatch.setattr(settings, "MEETINGS_ENABLED", True)
    search = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(tools.MeetingsService, "search", search)

    output = await tools.search_meetings(
        tools.MeetingSearchInput(query="roadmap", limit=5),
        ToolExecutionContext(
            user_id="user-1",
            tenant_id="user-1",
            run_id="run-1",
            provider_key="local",
        ),
    )

    assert output.meetings == []
    search.assert_awaited_once()
    kwargs = search.await_args.kwargs
    assert kwargs["statuses"] == ("ready", "completed")
    assert kwargs["query"] == "roadmap"
    assert kwargs["limit"] == 5
