"""Outbox operations that participate in the caller's transaction."""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.events.domain import DomainEvent
from backend.modules.events.repository import OutboxRepository

__all__ = ["latest_delivery_states", "record_event"]


async def record_event(db: AsyncSession, event: DomainEvent) -> None:
    """Persist an event without exposing its mutable ORM row or committing."""
    await OutboxRepository(db).enqueue(event)


async def latest_delivery_states(
    db: AsyncSession, *, event_type: str, aggregate_type: str, aggregate_ids: list[str]
) -> dict[str, tuple[str, datetime | None, int]]:
    return await OutboxRepository(db).latest_delivery_states(
        event_type=event_type, aggregate_type=aggregate_type, aggregate_ids=aggregate_ids
    )
