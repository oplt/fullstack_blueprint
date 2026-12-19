from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from backend.modules.memory.management import MemoryManagement
from backend.modules.memory.management_repository import MemoryManagementRepository
from backend.modules.memory.models import MemoryRegistry
from backend.tests.unit.memory.test_service_flow import _config, _registry_row, _service
from sqlalchemy.orm import Session


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("session_days", "global_days", "requested", "expected"),
    [
        (30, 90, 1, 1),
        (30, 7, None, 7),
        (2, 90, 12, 2),
    ],
)
async def test_session_write_applies_earliest_retention_limit(
    monkeypatch, session_days, global_days, requested, expected
):
    service, provider = _service(
        monkeypatch,
        payload={},
        config=_config(session_ttl_days=session_days, default_retention_days=global_days),
    )
    before = datetime.now(UTC)
    result = await service.remember(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        memory_level="session",
        memory_type="task_state",
        content="The current task is compiling.",
        retention_days=requested,
    )
    assert result.accepted
    expiry = service.registry_repo.register.await_args.kwargs["expires_at"]
    assert (
        before + timedelta(days=expected) <= expiry <= datetime.now(UTC) + timedelta(days=expected)
    )
    assert provider.added[0]["metadata"]["expires_at"] == expiry.isoformat()


@pytest.mark.asyncio
async def test_dedup_skips_matches_that_outlive_requested_retention(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    long_lived, short_lived = (_registry_row(memory_id=name) for name in ("long", "short"))
    for row, days in ((long_lived, 10), (short_lived, 1)):
        row.proposal_content = "The user prefers concise examples."
        row.provenance_json = '{"requested_expires_at": null}'
        row.expires_at = datetime.now(UTC) + timedelta(days=days)
    service.registry_repo.find_active_duplicates.return_value = [long_lived, short_lived]
    result = await service.remember(
        user_id="user-1",
        agent_id="default",
        memory_level="user",
        memory_type="preference",
        content=long_lived.proposal_content,
        retention_days=2,
    )
    assert result.registry_id == short_lived.id
    assert provider.added == []


@pytest.mark.asyncio
async def test_expired_versions_are_only_listed_under_expired_status():
    engine = sa.create_engine("sqlite+pysqlite:///:memory:")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
            connection.execute(
                sa.text(
                    "CREATE TABLE project_members (project_id VARCHAR, user_id VARCHAR, "
                    "PRIMARY KEY (project_id, user_id))"
                )
            )
            MemoryRegistry.__table__.create(connection)
            connection.execute(
                sa.insert(MemoryRegistry),
                [
                    dict(
                        id=status,
                        external_memory_id=status,
                        user_id="u",
                        memory_level="user",
                        status=status,
                        expires_at=datetime(2020, 1, 1, tzinfo=UTC),
                    )
                    for status in ("corrected", "superseded")
                ],
            )
            with Session(bind=connection) as session:
                repo = MemoryManagementRepository(
                    SimpleNamespace(
                        execute=AsyncMock(side_effect=session.execute),
                        scalar=AsyncMock(side_effect=session.scalar),
                    )
                )
                for status in ("corrected", "superseded"):
                    assert (await repo.page("u", limit=20, status=status))[1] == 0
                rows, total = await repo.page("u", limit=20, status="expired")
                assert total == 2
                assert {row.id for row in rows} == {"corrected", "superseded"}
    finally:
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "consent"),
    [
        ("corrected", "explicit"),
        ("active", "withdrawn"),
        ("delete_pending", "explicit"),
    ],
)
async def test_hidden_content_cannot_be_read_through_management_metadata(
    monkeypatch, status, consent
):
    service, _ = _service(monkeypatch, payload={})
    row = _registry_row(status=status)
    if status == "corrected":
        row.expires_at = datetime.now(UTC) - timedelta(days=1)
    row.consent_status = consent
    row.proposal_content = "A stored fact"
    row.provenance_json = '{"evidence":[{"quote":"A stored fact"}],"source_ref":"private-source"}'
    row.entities_json = '["Private person"]'
    record = await MemoryManagement(service).record(row)
    assert record.content == ""
    assert not record.content_available
    assert record.metadata.provenance == {"status": record.status}
    assert record.metadata.entities == []
    assert record.metadata.source_ref is None
