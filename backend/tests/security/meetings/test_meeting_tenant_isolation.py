"""Meeting service forwards the authorized tenant scope to persistence."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from backend.modules.meetings.service import MeetingsService
from backend.modules.speech.provider import SpeechError


@pytest.mark.asyncio
async def test_get_forwards_user_and_organization_scope():
    service = MeetingsService(AsyncMock())
    service.repo = AsyncMock()
    service.repo.get.return_value = None

    with pytest.raises(SpeechError) as error:
        await service.get("meeting-1", "user-1", "org-1")

    assert error.value.status_code == 404
    service.repo.get.assert_awaited_once_with("meeting-1", "user-1", organization_id="org-1")


@pytest.mark.asyncio
async def test_list_forwards_organization_scope():
    service = MeetingsService(AsyncMock())
    service.repo = AsyncMock()
    service.repo.list.return_value = ([], 0)

    await service.list("user-1", limit=10, offset=0, organization_id="org-1")

    service.repo.list.assert_awaited_once_with(
        "user-1", limit=10, offset=0, status=None, organization_id="org-1"
    )
