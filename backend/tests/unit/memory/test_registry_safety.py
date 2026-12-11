from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from backend.modules.memory.repository import MemoryRegistryRepository, _scoped_lock_key
from sqlalchemy.exc import IntegrityError


def _row(memory_id: str, **overrides):
    values = {
        "id": memory_id.removeprefix("proposal:"),
        "approved_from_version": None,
        "external_memory_id": memory_id,
        "user_id": "user-1",
        "agent_id": "default",
        "run_id": None,
        "project_id": None,
        "memory_level": "user",
        "memory_type": "preference",
        "scope": "user",
        "content_hash": "same-hash",
        "status": "active",
        "consent_status": "implicit",
        "version": 1,
        "supersedes_external_id": None,
        "provider_instance_id": None,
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


@pytest.mark.asyncio
async def test_supersession_requires_reciprocal_next_version() -> None:
    db = SimpleNamespace(flush=AsyncMock())
    repo = MemoryRegistryRepository(db)
    old = _row("old")
    non_reciprocal = _row("new")
    non_reciprocal.version = 3
    non_reciprocal.supersedes_external_id = "old"
    repo.get_by_external_id = AsyncMock(
        side_effect=lambda key: {"old": old, "new": non_reciprocal}[key]
    )

    with pytest.raises(ValueError, match="reciprocal"):
        await repo.mark_superseded("old", "new")

    assert old.status == "active"
    db.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_register_reloads_existing_row_after_concurrent_insert() -> None:
    existing = _row("proposal:deterministic", memory_type="preference")
    existing.status = "pending_confirmation"

    class _Nested:
        async def __aenter__(self):
            return None

        async def __aexit__(self, _exception_type, *_args):
            return False

    db = SimpleNamespace(
        add=Mock(),
        flush=AsyncMock(side_effect=IntegrityError("INSERT", {}, Exception("duplicate"))),
        expunge=Mock(),
        begin_nested=_Nested,
    )
    repo = MemoryRegistryRepository(db)
    repo.get_by_external_id = AsyncMock(side_effect=[None, existing])
    repo.get_by_registry_id = AsyncMock(return_value=None)

    registered = await repo.register(
        external_memory_id="proposal:deterministic",
        user_id="user-1",
        agent_id="default",
        run_id=None,
        project_id=None,
        memory_level="user",
        memory_type="preference",
        scope="user",
        content_hash="same-hash",
        status="pending_confirmation",
        registry_id="deterministic",
    )

    assert registered is existing
    assert db.flush.await_count == 1
    db.expunge.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mismatch",
    [
        {"user_id": "other-user"},
        {"id": "different"},
        {"consent_status": "explicit"},
        {"status": "deleted", "content_hash": "different"},
    ],
)
async def test_register_rejects_concurrent_identity_mismatch(mismatch) -> None:
    conflicting = _row("proposal:deterministic", **mismatch)

    class _Nested:
        async def __aenter__(self):
            return None

        async def __aexit__(self, _exception_type, *_args):
            return False

    db = SimpleNamespace(
        add=Mock(),
        flush=AsyncMock(side_effect=IntegrityError("INSERT", {}, Exception("duplicate"))),
        expunge=Mock(),
        begin_nested=_Nested,
    )
    repo = MemoryRegistryRepository(db)
    repo.get_by_external_id = AsyncMock(side_effect=[None, conflicting])
    repo.get_by_registry_id = AsyncMock(return_value=None)

    with pytest.raises(ValueError, match="conflicts"):
        await repo.register(
            external_memory_id="proposal:deterministic",
            user_id="user-1",
            agent_id="default",
            run_id=None,
            project_id=None,
            memory_level="user",
            memory_type="preference",
            scope="user",
            content_hash="same-hash",
            status="pending_confirmation",
            registry_id="deterministic",
        )


def test_scoped_lock_identity_is_stable_and_scope_specific() -> None:
    first = _scoped_lock_key("user-1", "user", "preference", None, None, "hash")
    same = _scoped_lock_key("user-1", "user", "preference", None, None, "hash")
    other_owner = _scoped_lock_key("user-2", "user", "preference", None, None, "hash")
    other_hash = _scoped_lock_key("user-1", "user", "preference", None, None, "other")

    assert first == same
    assert first != other_owner
    assert first != other_hash


@pytest.mark.asyncio
async def test_exact_dedup_lock_only_runs_on_postgresql() -> None:
    non_postgres = SimpleNamespace(bind=None, execute=AsyncMock())
    await MemoryRegistryRepository(non_postgres).lock_exact_duplicate_scope(
        user_id="user-1",
        content_hash="hash",
        memory_level="user",
        memory_type="preference",
        project_id=None,
        agent_id=None,
    )
    non_postgres.execute.assert_not_awaited()

    postgres = SimpleNamespace(
        bind=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        execute=AsyncMock(),
    )
    await MemoryRegistryRepository(postgres).lock_exact_duplicate_scope(
        user_id="user-1",
        content_hash="hash",
        memory_level="user",
        memory_type="preference",
        project_id=None,
        agent_id=None,
    )
    postgres.execute.assert_awaited_once()
    assert "pg_advisory_xact_lock" in str(postgres.execute.await_args.args[0])
