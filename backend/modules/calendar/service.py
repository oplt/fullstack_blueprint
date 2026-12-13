from datetime import date
from typing import cast

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.calendar.cache import invalidate_calendar_cache
from backend.modules.calendar.models import CalendarEntry
from backend.modules.calendar.repository import CalendarRepository
from backend.modules.calendar.schemas import (
    CalendarItemCreate,
    CalendarItemResponse,
    CalendarItemType,
)
from backend.modules.identity.public import UserSummary
from backend.modules.projects.public import (
    CalendarTaskCommand,
    ProjectCalendarTask,
    count_due_tasks,
    create_calendar_task,
    list_due_tasks,
)
from backend.modules.projects.schemas import TaskPriority, TaskStatus


class CalendarService:
    MAX_RANGE_DAYS = 378

    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = CalendarRepository(db)

    async def list_items_page(
        self, user: UserSummary, start_date: date, end_date: date, *, limit: int, offset: int
    ) -> tuple[list[CalendarItemResponse], int]:
        self._validate_range(start_date, end_date)
        entry_count = await self.repo.count_entries_by_user_and_range(user.id, start_date, end_date)
        task_count = await count_due_tasks(self.db, user.id, start_date, end_date)
        total = entry_count + task_count
        if offset >= total:
            return [], total

        # Each source can contribute at most offset + limit rows to the merged page.
        source_limit = offset + limit
        entries = await self.repo.list_entries_by_user_and_range(
            user.id, start_date, end_date, limit=source_limit
        )
        tasks = await list_due_tasks(self.db, user.id, start_date, end_date, limit=source_limit)
        items = [self._entry_to_response(entry) for entry in entries]
        items.extend(self._task_to_response(task) for task in tasks)
        items.sort(key=self._sort_key)
        return items[offset : offset + limit], total

    def _validate_range(self, start_date: date, end_date: date) -> None:
        if start_date > end_date:
            raise HTTPException(status_code=400, detail="Start date must be before end date")
        if (end_date - start_date).days > self.MAX_RANGE_DAYS:
            raise HTTPException(
                status_code=400,
                detail=f"Date range cannot exceed {self.MAX_RANGE_DAYS} days",
            )

    @staticmethod
    def _sort_key(item: CalendarItemResponse) -> tuple[str, str, str, str]:
        return (
            item.date.isoformat(),
            item.start_time.isoformat() if item.start_time else "99:99:99",
            item.created_at.isoformat(),
            item.id,
        )

    async def create_item(
        self, user: UserSummary, payload: CalendarItemCreate, *, commit: bool = True
    ) -> CalendarItemResponse:
        if payload.type == "task":
            response = await self._create_task_item(user, payload, commit=commit)
        else:
            response = await self._create_entry_item(user, payload, commit=commit)
        await invalidate_calendar_cache(user.id)
        return response

    async def _create_entry_item(
        self,
        user: UserSummary,
        payload: CalendarItemCreate,
        *,
        commit: bool = True,
    ) -> CalendarItemResponse:
        if payload.project_id:
            raise HTTPException(status_code=400, detail="Project can only be set for task items")
        if payload.assignee_id:
            raise HTTPException(status_code=400, detail="Assignee can only be set for task items")
        if payload.priority not in {None, "medium"}:
            raise HTTPException(status_code=400, detail="Priority can only be set for task items")
        if payload.end_time and not payload.start_time:
            raise HTTPException(
                status_code=400,
                detail="Start time is required when end time is set",
            )
        if payload.start_time and payload.end_time and payload.end_time <= payload.start_time:
            raise HTTPException(status_code=400, detail="End time must be after start time")

        entry = await self.repo.create_entry(
            user_id=user.id,
            entry_type=payload.type,
            title=payload.title.strip(),
            description=payload.description.strip() if payload.description else None,
            scheduled_for=payload.date,
            start_time=payload.start_time,
            end_time=payload.end_time,
        )
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        await self.db.refresh(entry)
        return self._entry_to_response(entry)

    async def _create_task_item(
        self,
        user: UserSummary,
        payload: CalendarItemCreate,
        *,
        commit: bool = True,
    ) -> CalendarItemResponse:
        if not payload.project_id:
            raise HTTPException(status_code=400, detail="Project is required when creating a task")

        task = await create_calendar_task(
            self.db,
            user.id,
            user,
            payload.project_id,
            CalendarTaskCommand(
                title=payload.title.strip(),
                description=payload.description.strip() if payload.description else None,
                due_date=payload.date,
                priority=payload.priority or "medium",
                assignee_id=payload.assignee_id or user.id,
            ),
            commit=commit,
        )
        return self._task_to_response(task)

    @staticmethod
    def _entry_to_response(entry: CalendarEntry) -> CalendarItemResponse:
        return CalendarItemResponse(
            id=entry.id,
            source="planner",
            type=cast(CalendarItemType, entry.type),
            title=entry.title,
            description=entry.description,
            date=entry.scheduled_for,
            start_time=entry.start_time,
            end_time=entry.end_time,
            created_at=entry.created_at,
        )

    @staticmethod
    def _task_to_response(task: ProjectCalendarTask) -> CalendarItemResponse:
        return CalendarItemResponse(
            id=task.id,
            source="task",
            type="task",
            title=task.title,
            description=task.description,
            date=task.due_date,
            project_id=task.project_id,
            project_name=task.project_name,
            priority=cast(TaskPriority, task.priority),
            status=cast(TaskStatus, task.status),
            created_at=task.created_at,
        )
