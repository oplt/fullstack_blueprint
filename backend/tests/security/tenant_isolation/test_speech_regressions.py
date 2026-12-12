"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.modules.speech.repository import SpeechRepository
from backend.tests.fixtures.speech import (
    seed_user_and_recording as _seed_user_and_recording,
)

pytestmark = [pytest.mark.security, pytest.mark.tenant_isolation]


@pytest.mark.asyncio
async def test_personal_and_organization_scope_are_disjoint(speech_db):
    _sessions, db, user_ids = speech_db
    user, personal, _service = await _seed_user_and_recording(db)
    _user2, organizational_response, _service2 = await _seed_user_and_recording(db)
    user_ids.extend([user.id, _user2.id])
    repo = SpeechRepository(db)
    organizational = await repo.get_recording(organizational_response.id, _user2.id)
    assert organizational is not None
    organizational.user_id = user.id
    organizational.organization_id = "org-1"
    await db.commit()
    assert await repo.get_recording(personal.id, user.id, organization_id=None) is not None
    assert await repo.get_recording(organizational.id, user.id, organization_id=None) is None
    assert await repo.get_recording(organizational.id, user.id, organization_id="org-1") is not None
    personal_rows, _ = await repo.list_recordings(user.id, limit=20, offset=0, organization_id=None)
    assert {row.id for row in personal_rows} == {personal.id}
