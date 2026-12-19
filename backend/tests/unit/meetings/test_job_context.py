"""Worker cache matching and failure classification remain fail closed."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.processing_policy import ProcessingPolicy
from backend.modules.meetings.job_context import (
    chunk_digest,
    current_meeting_policy,
    matching_cached_chunks,
)
from backend.modules.meetings.jobs import _retryable
from backend.modules.meetings.service import MeetingsService
from backend.modules.speech.provider import SpeechError


def test_changed_chunk_input_never_reuses_previous_output():
    chunk = [{"id": "seg-1", "text": "original"}]
    scope = {"provider": "local", "model": "model", "policy": ProcessingPolicy.LOCAL_ONLY}
    row = SimpleNamespace(
        chunk_index=0, input_digest=chunk_digest(chunk, **scope), output_json={"summary": "cached"}
    )
    assert matching_cached_chunks([row], [chunk], **scope)[0].summary == "cached"
    assert matching_cached_chunks([row], [[{"id": "seg-1", "text": "changed"}]], **scope) == {}
    assert matching_cached_chunks([row], [chunk], **{**scope, "model": "other"}) == {}


def test_only_transient_failures_are_retryable():
    assert _retryable(TimeoutError())
    assert not _retryable(ValueError("invalid evidence"))
    assert not _retryable(PermissionError("revoked"))


@pytest.mark.asyncio
@pytest.mark.parametrize("role", [None, "editor"])
async def test_worker_rechecks_organization_membership(monkeypatch, role):
    monkeypatch.setattr(
        "backend.modules.meetings.job_context.resolve_for_organization",
        AsyncMock(return_value=ProcessingPolicy.LOCAL_ONLY),
    )
    membership = AsyncMock(return_value=role)
    monkeypatch.setattr("backend.modules.meetings.job_context.organization_role", membership)
    service = MeetingsService(AsyncMock())
    service._owned = AsyncMock()
    meeting = SimpleNamespace(
        id="meeting", user_id="user", organization_id="org", project_id=None, recording_id=None
    )
    if role is None:
        with pytest.raises(SpeechError, match="Organization"):
            await current_meeting_policy(service, meeting)
    else:
        assert await current_meeting_policy(service, meeting) == ProcessingPolicy.LOCAL_ONLY
    membership.assert_awaited_once_with(service.db, "org", "user")
