"""Operational success events must follow successful commits."""

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.projects.service import ProjectsService


@pytest.mark.asyncio
async def test_project_created_is_logged_only_after_commit(caplog, monkeypatch):
    project = SimpleNamespace(id="project-1")
    service = object.__new__(ProjectsService)
    service.repo = SimpleNamespace(create=AsyncMock(return_value=project))
    service.db = SimpleNamespace(
        refresh=AsyncMock(),
        commit=AsyncMock(side_effect=RuntimeError("rollback")),
        flush=AsyncMock(),
    )
    with caplog.at_level(logging.INFO, logger="backend.modules.projects.service"):
        with pytest.raises(RuntimeError, match="rollback"):
            await service.create_project("owner-1", "private-name", None)
        await service.create_project("owner-1", "private-name", None, commit=False)
    assert not any(getattr(record, "event", None) == "project_created" for record in caplog.records)

    service.db.commit = AsyncMock()
    monkeypatch.setattr(
        "backend.modules.projects.service.invalidate_project_list_cache", AsyncMock()
    )
    with caplog.at_level(logging.INFO, logger="backend.modules.projects.service"):
        await service.create_project("owner-1", "private-name", None)
    events = [
        record for record in caplog.records if getattr(record, "event", None) == "project_created"
    ]
    assert len(events) == 1
    assert "private-name" not in events[0].getMessage()
