"""Reanalysis must retain executed commitments instead of duplicating them."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.meetings.analysis_contracts import (
    CommitmentCandidate,
    EvidenceRef,
    MeetingAnalysis,
)
from backend.modules.meetings.service import MeetingsService


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "existing_assignee,status",
    [
        ("user-2", "executed"),
        ("user-3", "executed"),
        ("user-3", "approved"),
    ],
)
async def test_reanalysis_reuses_executed_action_with_changed_title(existing_assignee, status):
    service = MeetingsService(AsyncMock())
    meeting = SimpleNamespace(id="meeting-1", user_id="user-1", project_id="project-1")
    executed = SimpleNamespace(
        id="action-1",
        title="Prepare Keycloak integration",
        status=status,
        assignee_id=existing_assignee,
        evidence_json=[{"segment_id": "seg-1", "start_ms": 0, "end_ms": 1000}],
        parameters_hash="old-hash",
        revision=1,
        parameters_json={"project_id": "project-1"},
    )
    service.repo = AsyncMock()
    service.repo.list_actions.return_value = [executed]
    service.repo.get_action_by_key.return_value = None
    analysis = MeetingAnalysis(
        summary="",
        commitments=[
            CommitmentCandidate(
                title="Prepare the Keycloak integration",
                status="accepted",
                assignee_mention="Alex",
                evidence=[EvidenceRef(segment_id="seg-1")],
            )
        ],
    )

    actions, unresolved = await service._persist_analysis_actions(
        meeting,
        analysis,
        [
            {
                "id": "seg-1",
                "start_ms": 0,
                "end_ms": 1000,
                "text": "I will prepare the Keycloak integration.",
            }
        ],
        2,
        participants=[
            SimpleNamespace(
                user_id="user-2",
                display_name="Alex",
                speaker_label="Speaker 2",
                identity_verified=True,
            )
        ],
        allowed_user_ids={"user-2"},
        meeting_date=date(2026, 12, 1),
    )

    assert actions == [executed]
    assert executed.status == status
    service.repo.add_action.assert_not_awaited()
    assert bool(unresolved) is (existing_assignee != "user-2")
