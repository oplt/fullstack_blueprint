"""Meeting creation exposes expected domain errors through the HTTP boundary."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.meetings import router
from backend.modules.meetings.schemas import MeetingCreate
from backend.modules.speech.provider import SpeechError
from fastapi import HTTPException


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404, 409, 422])
async def test_create_maps_expected_errors(monkeypatch, status):
    create = AsyncMock(side_effect=SpeechError(status, "Creation rejected"))
    monkeypatch.setattr(router, "_service", lambda _db: SimpleNamespace(create=create))

    with pytest.raises(HTTPException) as error:
        await router.create_meeting(
            MeetingCreate(),
            db=AsyncMock(),
            current_user=SimpleNamespace(id="user"),
            organization_id="org",
        )

    assert error.value.status_code == status
    assert error.value.detail == "Creation rejected"
