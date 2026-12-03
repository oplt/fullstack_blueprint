from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.memory.repository import MemoryRegistryRepository


def _row(memory_id: str, **overrides):
    values = {
        "external_memory_id": memory_id,
        "user_id": "user-1",
        "agent_id": "default",
        "run_id": None,
        "project_id": None,
        "memory_level": "user",
        "scope": "user",
        "content_hash": "same-hash",
        "status": "active",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.asyncio
async def test_register_rejects_external_id_owner_collision() -> None:
    db = SimpleNamespace(flush=AsyncMock())
    repo = MemoryRegistryRepository(db)
    repo.get_by_external_id = AsyncMock(return_value=_row("external-1"))

    with pytest.raises(ValueError, match="conflicts"):
        await repo.register(
            external_memory_id="external-1",
            user_id="user-2",
            agent_id="default",
            run_id=None,
            project_id=None,
            memory_level="user",
            memory_type="preference",
            scope="user",
            content_hash="same-hash",
        )

    db.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_supersession_rejects_self_and_cross_scope() -> None:
    db = SimpleNamespace(flush=AsyncMock())
    repo = MemoryRegistryRepository(db)
    old = _row("old")
    other_user = _row("new", user_id="user-2")
    repo.get_by_external_id = AsyncMock(
        side_effect=lambda key: {"old": old, "new": other_user}[key]
    )

    assert await repo.mark_superseded("old", "old") is None
    with pytest.raises(ValueError, match="across scopes"):
        await repo.mark_superseded("old", "new")

    assert old.status == "active"
    db.flush.assert_not_awaited()
