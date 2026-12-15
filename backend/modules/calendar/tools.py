"""Calendar tools: authorized reads and approval-gated event creation."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, model_validator

from backend.core.db.session import SessionLocal
from backend.modules.agents.contracts import (
    ApprovalRequirement,
    ToolAuditPolicy,
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolSideEffect,
    TypedToolRegistry,
)
from backend.modules.calendar.schemas import CalendarItemCreate
from backend.modules.calendar.service import CalendarService
from backend.modules.identity.public import get_user

_MAX_RANGE_DAYS = 90
_MAX_BUSY_ITEMS = 50


class CalendarRangeInput(BaseModel):
    start_date: date
    end_date: date | None = None

    @model_validator(mode="after")
    def bounded_range(self):
        end = self.end_date or self.start_date
        if end < self.start_date:
            raise ValueError("end_date must not precede start_date")
        if (end - self.start_date).days > _MAX_RANGE_DAYS:
            raise ValueError("Calendar range cannot exceed 90 days")
        self.end_date = end
        return self


class CalendarAvailabilityInput(BaseModel):
    day: date
    start_time: time = time(9, 0)
    end_time: time = time(17, 0)

    @model_validator(mode="after")
    def ordered_window(self):
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        return self


class CalendarCreateEventInput(BaseModel):
    title: str = Field(min_length=2, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    day: date
    start_time: time | None = None
    end_time: time | None = None
    type: Literal["event", "appointment"] = "event"


class CurrentDateTimeInput(BaseModel):
    timezone: str | None = Field(
        default=None,
        max_length=64,
        description="IANA timezone such as Europe/Brussels. Omit to use the server timezone.",
    )


class CalendarListOutput(BaseModel):
    items: list[dict] = Field(default_factory=list)
    start_date: str
    end_date: str


class CalendarAvailabilityOutput(BaseModel):
    day: str
    window_start: str
    window_end: str
    available: bool
    busy: list[dict] = Field(default_factory=list)


class CalendarEventOutput(BaseModel):
    item: dict


class CurrentDateTimeOutput(BaseModel):
    timezone: str
    local_datetime: str
    date: str
    time: str
    utc_datetime: str
    utc_offset: str


def current_datetime(payload: CurrentDateTimeInput, _context) -> CurrentDateTimeOutput:
    if payload.timezone:
        try:
            timezone = ZoneInfo(payload.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ToolExecutionDenied("Unknown IANA timezone") from exc
    else:
        timezone = datetime.now().astimezone().tzinfo or UTC
    now = datetime.now(timezone)
    return CurrentDateTimeOutput(
        timezone=str(now.tzinfo),
        local_datetime=now.isoformat(timespec="seconds"),
        date=now.date().isoformat(),
        time=now.time().isoformat(timespec="seconds"),
        utc_datetime=now.astimezone(UTC).isoformat(timespec="seconds"),
        utc_offset=now.strftime("%z"),
    )


async def _user(db, context: ToolExecutionContext):
    if context.organization_id is not None:
        raise ToolExecutionDenied("Calendar is personal-only in organization scope")
    user = await get_user(db, context.user_id)
    if user is None:
        raise ToolExecutionDenied("Authenticated user not found")
    return user


async def list_events(payload: CalendarRangeInput, context: ToolExecutionContext):
    end = payload.end_date or payload.start_date
    async with SessionLocal() as db:
        user = await _user(db, context)
        try:
            items, _ = await CalendarService(db).list_items_page(
                user, payload.start_date, end, limit=100, offset=0
            )
        except Exception as exc:
            raise ToolExecutionDenied("Calendar is temporarily unavailable") from exc
    return CalendarListOutput(
        items=[item.model_dump(mode="json") for item in items],
        start_date=payload.start_date.isoformat(),
        end_date=end.isoformat(),
    )


async def check_availability(payload: CalendarAvailabilityInput, context: ToolExecutionContext):
    async with SessionLocal() as db:
        user = await _user(db, context)
        try:
            service = CalendarService(db)
            offset = 0
            busy: list[dict] = []
            window_start = datetime.combine(payload.day, payload.start_time)
            window_end = datetime.combine(payload.day, payload.end_time)
            while True:
                items, total = await service.list_items_page(
                    user, payload.day, payload.day, limit=200, offset=offset
                )
                for item in items:
                    if item.start_time is None:
                        continue
                    item_end = item.end_time or item.start_time
                    start = datetime.combine(item.date, item.start_time)
                    end = datetime.combine(item.date, item_end)
                    if start < window_end and end > window_start and len(busy) < _MAX_BUSY_ITEMS:
                        busy.append(
                            {
                                "id": item.id,
                                "title": item.title,
                                "start_time": item.start_time.isoformat(),
                                "end_time": item.end_time.isoformat() if item.end_time else None,
                            }
                        )
                offset += len(items)
                if offset >= total or not items or len(busy) >= _MAX_BUSY_ITEMS:
                    break
        except Exception as exc:
            raise ToolExecutionDenied("Calendar is temporarily unavailable") from exc
    return CalendarAvailabilityOutput(
        day=payload.day.isoformat(),
        window_start=payload.start_time.isoformat(),
        window_end=payload.end_time.isoformat(),
        available=not busy,
        busy=busy,
    )


async def create_event(payload: CalendarCreateEventInput, context: ToolExecutionContext):
    if context.db is not None:
        db, owns_session = context.db, False
    else:
        db, owns_session = SessionLocal(), True
    try:
        user = await _user(db, context)
        item = await CalendarService(db).create_item(
            user,
            CalendarItemCreate(
                type=payload.type,
                title=payload.title,
                description=payload.description,
                date=payload.day,
                start_time=payload.start_time,
                end_time=payload.end_time,
            ),
            commit=owns_session,
        )
        return CalendarEventOutput(item=item.model_dump(mode="json"))
    finally:
        if owns_session:
            await db.close()


def register_calendar_tools(registry: TypedToolRegistry) -> None:
    read = frozenset({"ai.tool.read"})
    write = frozenset({"ai.tool.write"})
    registry.register(
        ToolDefinition(
            identifier="calendar.list_events",
            description="List authorized calendar entries and due tasks for a bounded date range.",
            required_permissions=read,
            side_effect=ToolSideEffect.READ_ONLY,
        ),
        input_model=CalendarRangeInput,
        output_model=CalendarListOutput,
        handler=list_events,
    )
    registry.register(
        ToolDefinition(
            identifier="calendar.current_datetime",
            description="Get the current date and time, optionally in an IANA timezone.",
            required_permissions=read,
            side_effect=ToolSideEffect.READ_ONLY,
        ),
        input_model=CurrentDateTimeInput,
        output_model=CurrentDateTimeOutput,
        handler=current_datetime,
    )
    registry.register(
        ToolDefinition(
            identifier="calendar.check_availability",
            description="Check whether a time window on one day has overlapping calendar items.",
            required_permissions=read,
            side_effect=ToolSideEffect.READ_ONLY,
        ),
        input_model=CalendarAvailabilityInput,
        output_model=CalendarAvailabilityOutput,
        handler=check_availability,
    )
    registry.register(
        ToolDefinition(
            identifier="calendar.create_event",
            description="Create a calendar event. Requires approval before writing.",
            required_permissions=write,
            side_effect=ToolSideEffect.DATA_MODIFYING,
            approval_requirement=ApprovalRequirement.ALWAYS,
            audit_policy=ToolAuditPolicy.FULL,
            idempotent=False,
        ),
        input_model=CalendarCreateEventInput,
        output_model=CalendarEventOutput,
        handler=create_event,
    )
