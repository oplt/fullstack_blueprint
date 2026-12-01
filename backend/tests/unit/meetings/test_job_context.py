"""Worker cache matching and failure classification remain fail closed."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.core.processing_policy import ProcessingPolicy
from backend.modules.meetings.job_context import (
    chunk_digest,
    current_meeting_policy,
    matching_cached_chunks,
)
from backend.modules.meetings.jobs import _retryable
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
async def test_worker_rechecks_organization_membership(monkeypatch):
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(
        "backend.modules.meetings.job_context.resolve_for_organization",
        AsyncMock(return_value=ProcessingPolicy.LOCAL_ONLY),
    )
    service = SimpleNamespace(
        db=None,
        _owned=AsyncMock(),
        organizations=SimpleNamespace(get_membership=AsyncMock(return_value=None)),
    )
    meeting = SimpleNamespace(
        id="meeting", user_id="user", organization_id="org", project_id=None, recording_id=None
    )
    with pytest.raises(SpeechError, match="Organization"):
        await current_meeting_policy(service, meeting)
