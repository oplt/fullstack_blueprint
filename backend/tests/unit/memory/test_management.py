"""Management SQL must count/filter the registry, not provider top-k."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from backend.modules.memory import search
from backend.modules.memory.domain import MemoryLevel, MemoryMetadata, MemoryType
from backend.modules.memory.management import MemoryManagement, record_status
from backend.modules.memory.management_repository import MemoryManagementRepository
from backend.modules.memory.metadata import proposal_identity
from backend.modules.memory.models import MemoryRegistry
from backend.tests.unit.memory.test_hybrid_search import item
from backend.tests.unit.memory.test_service_flow import _registry_row, _service
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def test_expired_corrected_version_is_hidden_from_history():
    row = _registry_row(status="corrected")
    row.expires_at = datetime(2020, 1, 1, tzinfo=UTC)
    assert record_status(row) == "expired"


@pytest.mark.asyncio
async def test_management_does_not_fetch_withdrawn_content(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    row = _registry_row(memory_id="withdrawn")
    row.consent_status = "withdrawn"
    provider.get = AsyncMock()

    record = await MemoryManagement(service).record(row)

    assert not record.content_available
    provider.get.assert_not_awaited()


def test_version_links_reject_self_links_and_branches():
    engine = sa.create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
        MemoryRegistry.__table__.create(connection)
        connection.execute(
            sa.insert(MemoryRegistry),
            [dict(id="first", external_memory_id="first", memory_level="user", version=1)],
        )
        with pytest.raises(IntegrityError):
            connection.execute(
                sa.insert(MemoryRegistry),
                [
                    dict(
                        id="self",
                        external_memory_id="self",
                        memory_level="user",
                        version=2,
                        supersedes_external_id="self",
                    )
                ],
            )
        connection.execute(
            sa.insert(MemoryRegistry),
            [
                dict(
                    id="second",
                    external_memory_id="second",
                    memory_level="user",
                    version=2,
                    supersedes_external_id="first",
                )
            ],
        )
        with pytest.raises(IntegrityError):
            connection.execute(
                sa.insert(MemoryRegistry),
                [
                    dict(
                        id="branch",
                        external_memory_id="branch",
                        memory_level="user",
                        version=2,
                        supersedes_external_id="first",
                    )
                ],
            )


@pytest.mark.asyncio
async def test_registry_pagination_beyond_provider_cap_and_scoped_totals():
    engine = sa.create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
        connection.execute(
            sa.text("CREATE TABLE project_members (project_id VARCHAR, user_id VARCHAR)")
        )
        connection.execute(sa.text("INSERT INTO project_members VALUES ('p', 'u')"))
        MemoryRegistry.__table__.create(connection)
        connection.execute(
            sa.insert(MemoryRegistry),
            [
                dict(
                    id=f"r-{number:04d}",
                    external_memory_id=f"external-{number}",
                    user_id="u",
                    agent_id=f"a-{number % 3}",
                    run_id=f"run-{number % 7}",
                    project_id="p" if number % 5 == 0 else None,
                    memory_level="project" if number % 5 == 0 else "session",
                    memory_type="fact",
                    status="active",
                    created_at=datetime(2026, 1, 1, tzinfo=UTC),
                )
                for number in range(260)
            ],
        )
        connection.execute(
            sa.insert(MemoryRegistry),
            [
                dict(
                    id="private",
                    external_memory_id="private",
                    user_id="u",
                    project_id="revoked",
                    memory_level="project",
                    memory_type="fact",
                    status="active",
                )
            ],
        )
        with Session(bind=connection) as session:
            db = SimpleNamespace(
                execute=AsyncMock(side_effect=session.execute),
                scalar=AsyncMock(side_effect=session.scalar),
            )
            repo = MemoryManagementRepository(db)
            rows, total = await repo.page("u", limit=20, offset=240)
            assert total == 260
            assert len(rows) == 20
            assert rows[0].id == "r-0019"
            assert (await repo.page("u", limit=20, offset=0))[1] == total
            assert (await repo.page("other", limit=20, offset=0))[1] == 0
            assert (await repo.page("u", limit=20, agent_id="a-2"))[1] == 86
            assert (await repo.page("u", limit=20, memory_level="project"))[1] == 52

            exported, after = [], None
            cutoff = datetime.now(UTC)
            while batch := await repo.export_batch("u", cutoff, after, limit=37):
                exported.extend(batch)
                after = (batch[-1].created_at, batch[-1].id)
            assert len(exported) == len({row.id for row in exported}) == 260
            assert {row.agent_id for row in exported} == {"a-0", "a-1", "a-2"}
            assert {row.project_id for row in exported} == {None, "p"}
            assert {row.run_id for row in exported} == {f"run-{n}" for n in range(7)}


@pytest.mark.asyncio
async def test_pending_candidates_are_local_and_do_not_touch_provider(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    result = await service.remember(
        user_id="user-1",
        agent_id="default",
        content="A proposed fact.",
        memory_level="user",
        status="pending_confirmation",
        source="chat",
    )
    assert result.status == "pending_confirmation"
    assert provider.added == []
    saved = service.registry_repo.register.await_args.kwargs
    assert saved["proposal_content"] == "A proposed fact."


def test_proposal_identity_includes_level_to_avoid_cross_scope_collisions():
    user = MemoryMetadata(MemoryLevel.USER, MemoryType.FACT, "u", "a")
    agent = MemoryMetadata(MemoryLevel.AGENT, MemoryType.FACT, "u", "a")
    assert proposal_identity(user, "hash", None, None) != proposal_identity(
        agent, "hash", None, None
    )


@pytest.mark.asyncio
async def test_management_never_hydrates_content_from_another_provider_id(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    row = _registry_row(memory_id="owned")
    row.id, row.content_hash = "registry-row", None  # Legacy rows have no content hash.
    foreign = item()
    foreign.id, foreign.content = "foreign", "Another user's private content"
    provider.get = AsyncMock(return_value=foreign)

    record = await MemoryManagement(service).record(row)

    assert record.id == "registry:registry-row"
    assert not record.content_available
    assert record.content == ""
    assert record.metadata.user_id == "user-1"


@pytest.mark.asyncio
async def test_hydration_queue_does_not_consume_provider_timeout(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    service.config = replace(service.config, max_concurrency=1)
    monkeypatch.setattr(search, "SEARCH_TIMEOUT_SECONDS", 0.1)

    async def get(memory_id):
        await asyncio.sleep(0.03)
        record = item()
        record.id = memory_id
        return record

    provider.get = get
    rows = [_registry_row(memory_id=f"external-{n}") for n in range(8)]
    for number, row in enumerate(rows):
        row.id, row.content_hash = f"r-{number}", None

    records = await MemoryManagement(service).records("user-1", rows)

    assert len(records) == 8
    assert all(record.content_available for record in records)


@pytest.mark.asyncio
async def test_management_records_are_serial_on_shared_session(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    service.config = replace(service.config, max_concurrency=4)
    active = 0
    max_active = 0

    async def get(memory_id):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        record = item()
        record.id = memory_id
        active -= 1
        return record

    provider.get = get
    rows = [_registry_row(memory_id=f"serial-{number}") for number in range(4)]
    for number, row in enumerate(rows):
        row.id, row.content_hash = f"serial-row-{number}", None

    records = await MemoryManagement(service).records("user-1", rows)

    assert len(records) == 4
    assert max_active == 1


@pytest.mark.asyncio
async def test_export_retains_local_proposals_during_provider_outage(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    provider.available = False
    row = _registry_row(memory_id="proposal:local", status="pending_confirmation")
    row.id, row.content_hash, row.proposal_content = "r-local", None, "Locally retained proposal"
    row.created_at = datetime.now(UTC)
    batches = AsyncMock(side_effect=[[row], []])
    monkeypatch.setattr(MemoryManagementRepository, "export_batch", batches)

    records = await service.export_user_memories(user_id="user-1")

    assert len(records) == 1
    assert records[0].content == "Locally retained proposal"
    assert records[0].content_available
