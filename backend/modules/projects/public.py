"""Typed project operations consumed by calendar and other modules."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.identity.public import UserSummary
from backend.modules.projects.repository import ProjectsRepository
from backend.modules.projects.schemas import ProjectTaskCreate
from backend.modules.projects.service import ProjectsService

__all__ = [
    "CalendarTaskCommand",
    "ProjectCalendarTask",
    "count_due_tasks",
    "create_calendar_task",
    "has_project_membership",
    "list_due_tasks",
]


@dataclass(frozen=True, slots=True)
class CalendarTaskCommand:
    title: str
    description: str | None
    due_date: date
    priority: Literal["low", "medium", "high", "urgent"]
    assignee_id: str


@dataclass(frozen=True, slots=True)
class ProjectCalendarTask:
    id: str
    title: str
    description: str | None
    due_date: date
    priority: str
    status: str
    created_at: datetime
    project_id: str
    project_name: str


def _calendar_task(task, project) -> ProjectCalendarTask:
    if task.due_date is None:
        raise ValueError("Calendar project task is missing a due date")
    return ProjectCalendarTask(
        id=task.id,
        title=task.title,
        description=task.description,
        due_date=task.due_date,
        priority=task.priority,
        status=task.status,
        created_at=task.created_at,
        project_id=project.id,
        project_name=project.name,
    )


async def count_due_tasks(db: AsyncSession, user_id: str, start_date: date, end_date: date) -> int:
    return await ProjectsRepository(db).count_tasks_due_for_user(user_id, start_date, end_date)


async def list_due_tasks(
    db: AsyncSession,
    user_id: str,
    start_date: date,
    end_date: date,
    *,
    limit: int,
) -> list[ProjectCalendarTask]:
    rows = await ProjectsRepository(db).list_tasks_due_for_user(
        user_id, start_date, end_date, limit=limit
    )
    return [_calendar_task(task, project) for task, project in rows]


async def has_project_membership(db: AsyncSession, project_id: str, user_id: str) -> bool:
    return await ProjectsRepository(db).get_membership(project_id, user_id) is not None


async def create_calendar_task(
    db: AsyncSession,
    user_id: str,
    actor: UserSummary,
    project_id: str,
    command: CalendarTaskCommand,
    *,
    commit: bool,
) -> ProjectCalendarTask:
    service = ProjectsService(db)
    task, _assignee = await service.create_task(
        user_id,
        actor,
        project_id,
        ProjectTaskCreate(
            title=command.title,
            description=command.description,
            status="todo",
            priority=command.priority,
            due_date=command.due_date,
            assignee_id=command.assignee_id,
        ),
        commit=commit,
    )
    project = await service.get_project(user_id, project_id)
    return _calendar_task(task, project)
