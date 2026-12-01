"""Module-owned write tools join the durable ledger transaction."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.agents.contracts import ToolExecutionContext
from backend.modules.notes import tools as note_tools
from backend.modules.notes.schemas import NoteResponse


def _note() -> NoteResponse:
    now = datetime.now(UTC)
    return NoteResponse(
        id="note-1",
        title="Transactional note",
        body="body",
        summary="body",
        category="idea",
        tags=[],
        status="active",
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_notes_create_uses_the_bound_ledger_session(monkeypatch):
    db = SimpleNamespace()
    service = SimpleNamespace(create=AsyncMock(return_value=_note()))
    seen: list[object] = []

    def service_factory(bound_db):
        seen.append(bound_db)
        return service

    monkeypatch.setattr(note_tools, "NotesService", service_factory)
    context = ToolExecutionContext(
        user_id="user-1",
        tenant_id="user-1",
        run_id="run-1",
        permissions=frozenset({"ai.tool.write"}),
        db=db,
    )
    output = await note_tools.create_note(
        note_tools.NotesCreateInput(title="Transactional note", body="body"), context
    )
    assert output.note["id"] == "note-1"
    assert seen == [db]
    assert service.create.await_args.kwargs["commit"] is False
