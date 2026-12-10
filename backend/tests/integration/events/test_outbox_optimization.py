from datetime import UTC, datetime, timedelta

import pytest
from backend.modules.events.domain import DomainEvent
from backend.modules.events.models import OutboxEvent
from backend.modules.events.service import OutboxService
from sqlalchemy import event as sa_event
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


def _event(key: str) -> DomainEvent:
    return DomainEvent(
        event_id=f"outbox-optimization-{key}",
        event_type="test.created.v1",
        aggregate_type="test",
        aggregate_id=key,
        producer="test",
        payload={"key": key},
    )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_prior_publication_is_visible_before_later_handler_failure(migrated_db):
    _, db = migrated_db
    service = OutboxService(db)
    first = await service.enqueue(_event("first"))
    second = await service.enqueue(_event("second"))
    first_id = first.id
    first.created_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    observed_status: list[str | None] = []

    async def handler(event: DomainEvent) -> None:
        if event.aggregate_id == "second":
            async with AsyncSession(db.bind) as observer:
                published = await observer.scalar(
                    select(OutboxEvent.status).where(OutboxEvent.id == first_id)
                )
                observed_status.append(published)
            raise RuntimeError("broker unavailable")

    assert await service.publish_pending({"test.created.v1": handler}, limit=2) == 1
    assert observed_status == ["published"]
    await db.refresh(first)
    await db.refresh(second)
    assert first.status == "published"
    assert second.status == "pending"
    assert second.attempts == 1


@pytest.mark.asyncio
@pytest.mark.integration
async def test_unknown_event_reaches_dead_letter(migrated_db):
    _, db = migrated_db
    row = await OutboxService(db).enqueue(_event("unknown"))
    row.attempts = 9
    await db.commit()
    assert await OutboxService(db).publish_pending({}, limit=1) == 0
    await db.refresh(row)
    assert row.status == "dead_letter"
    assert row.last_error == "LookupError"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_enqueue_insert_returns_row_without_select(migrated_db):
    _, db = migrated_db
    statements: list[str] = []

    def record(_connection, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    sa_event.listen(db.bind.sync_engine, "before_cursor_execute", record)
    domain_event = _event("insert")
    try:
        row = await OutboxService(db).enqueue(domain_event)
    finally:
        sa_event.remove(db.bind.sync_engine, "before_cursor_execute", record)
    assert row.event_id == "outbox-optimization-insert"
    assert len(statements) == 1
    assert "INSERT INTO outbox_events" in statements[0]
    await db.commit()
    duplicate = await OutboxService(db).enqueue(domain_event)
    assert duplicate.id == row.id
