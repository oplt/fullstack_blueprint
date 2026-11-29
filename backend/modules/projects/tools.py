"""Module-owned project tools registered in the shared TypedToolRegistry."""

from __future__ import annotations

from datetime import date
from typing import cast

from pydantic import BaseModel, Field

from backend.core.config import settings
from backend.modules.agents.contracts import (
    ApprovalRequirement,
    ToolAuditPolicy,
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolSideEffect,
    TypedToolRegistry,
)
from backend.modules.projects.schemas import (
    ProjectTaskCreate,
    ProjectTaskMoveRequest,
    ProjectTaskUpdate,
    TaskPriority,
    TaskStatus,
)
from backend.modules.projects.service import ProjectsService


class ListProjectsInput(BaseModel):
    limit: int = Field(default=20, ge=1, le=50)


class ProjectRefInput(BaseModel):
    project_id: str = Field(min_length=1, max_length=64)


class ListTasksInput(ProjectRefInput):
    limit: int = Field(default=50, ge=1, le=100)


class TaskRefInput(ProjectRefInput):
    task_id: str = Field(min_length=1, max_length=64)


class CreateTaskInput(ProjectRefInput):
    title: str = Field(min_length=2, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    priority: str = Field(default="medium", max_length=16)
    due_date: date | None = None
    assignee_id: str | None = Field(default=None, max_length=64)


class UpdateTaskInput(TaskRefInput):
    title: str | None = Field(default=None, min_length=2, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    status: str | None = Field(default=None, max_length=32)
    priority: str | None = Field(default=None, max_length=16)
    due_date: date | None = None
    assignee_id: str | None = Field(default=None, max_length=64)


class MoveTaskInput(TaskRefInput):
    status: str = Field(min_length=1, max_length=32)
    before_task_id: str | None = Field(default=None, max_length=64)


class ProjectListOutput(BaseModel):
    projects: list[dict]


class ProjectOutput(BaseModel):
    project: dict


class TaskListOutput(BaseModel):
    tasks: list[dict]


class TaskOutput(BaseModel):
    task: dict


def _task_dict(task, assignee=None) -> dict:
    return {
        "id": task.id,
        "project_id": task.project_id,
        "title": task.title,
        "description": task.description,
        "status": task.status,
        "priority": task.priority,
        "due_date": task.due_date.isoformat() if task.due_date else None,
        "assignee_id": task.assignee_id,
        "assignee_name": getattr(assignee, "full_name", None),
        "position": task.position,
    }


async def _actor(context: ToolExecutionContext):
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.identity.repository import IdentityRepository  # noqa: PLC0415

    db = SessionLocal()
    user = await IdentityRepository(db).get_user_by_id(context.user_id)
    if user is None:
        await db.close()
        raise ToolExecutionDenied("Authenticated user not found")
    return db, user


async def list_projects(payload: ListProjectsInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, _user = await _actor(_context)
    try:
        projects, _total = await ProjectsService(db).list_projects(
            _context.user_id, limit=payload.limit, offset=0
        )
        return ProjectListOutput(projects=[project.model_dump(mode="json") for project in projects])
    finally:
        await db.close()


async def get_project(payload: ProjectRefInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, _user = await _actor(_context)
    try:
        project = await ProjectsService(db).get_project(_context.user_id, payload.project_id)
        return ProjectOutput(
            project={
                "id": project.id,
                "name": project.name,
                "description": project.description,
                "created_at": project.created_at.isoformat(),
            }
        )
    finally:
        await db.close()


async def list_tasks(payload: ListTasksInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, _user = await _actor(_context)
    try:
        tasks, _total = await ProjectsService(db).list_tasks(
            _context.user_id, payload.project_id, limit=payload.limit, offset=0
        )
        return TaskListOutput(tasks=[_task_dict(task, assignee) for task, assignee in tasks])
    finally:
        await db.close()


async def get_task(payload: TaskRefInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, _user = await _actor(_context)
    try:
        service = ProjectsService(db)
        await service.get_project(_context.user_id, payload.project_id)
        task = await service.repo.get_task_with_assignee(payload.project_id, payload.task_id)
        if task is None:
            raise ToolExecutionDenied("Task not found")
        return TaskOutput(task=_task_dict(task[0], task[1]))
    finally:
        await db.close()


async def create_task(payload: CreateTaskInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, actor = await _actor(_context)
    try:
        priority = (
            payload.priority
            if payload.priority in {"low", "medium", "high", "urgent"}
            else "medium"
        )
        task, assignee = await ProjectsService(db).create_task(
            _context.user_id,
            actor,
            payload.project_id,
            ProjectTaskCreate(
                title=payload.title,
                description=payload.description,
                priority=cast(TaskPriority, priority),
                due_date=payload.due_date,
                assignee_id=payload.assignee_id,
            ),
        )
        return TaskOutput(task=_task_dict(task, assignee))
    finally:
        await db.close()


async def update_task(payload: UpdateTaskInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, actor = await _actor(_context)
    try:
        priority = (
            payload.priority if payload.priority in {"low", "medium", "high", "urgent"} else None
        )
        task, assignee = await ProjectsService(db).update_task(
            _context.user_id,
            actor,
            payload.project_id,
            payload.task_id,
            ProjectTaskUpdate(
                title=payload.title,
                description=payload.description,
                status=cast(TaskStatus | None, payload.status),
                priority=cast(TaskPriority | None, priority),
                due_date=payload.due_date,
                assignee_id=payload.assignee_id,
            ),
        )
        return TaskOutput(task=_task_dict(task, assignee))
    finally:
        await db.close()


async def move_task(payload: MoveTaskInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, actor = await _actor(_context)
    try:
        rows = await ProjectsService(db).move_task(
            _context.user_id,
            actor,
            payload.project_id,
            ProjectTaskMoveRequest(
                task_id=payload.task_id,
                status=cast(TaskStatus, payload.status),
                before_task_id=payload.before_task_id,
            ),
        )
        for task, assignee in rows:
            if task.id == payload.task_id:
                return TaskOutput(task=_task_dict(task, assignee))
        raise ToolExecutionDenied("Moved task was not found")
    finally:
        await db.close()


_READ = frozenset()
_WRITE = frozenset()


def register_project_tools(registry: TypedToolRegistry) -> None:
    for identifier, description, input_model, output_model, handler in (
        (
            "projects.list",
            "List authorized projects.",
            ListProjectsInput,
            ProjectListOutput,
            list_projects,
        ),
        (
            "projects.get",
            "Get one authorized project.",
            ProjectRefInput,
            ProjectOutput,
            get_project,
        ),
        (
            "projects.list_tasks",
            "List authorized project tasks.",
            ListTasksInput,
            TaskListOutput,
            list_tasks,
        ),
        (
            "projects.get_task",
            "Get one authorized project task.",
            TaskRefInput,
            TaskOutput,
            get_task,
        ),
    ):
        registry.register(
            ToolDefinition(
                identifier=identifier,
                version=1,
                description=description,
                required_permissions=_READ,
                side_effect=ToolSideEffect.READ_ONLY,
                audit_policy=ToolAuditPolicy.METADATA,
            ),
            input_model=input_model,
            output_model=output_model,
            handler=handler,
        )
    for identifier, description, input_model, handler in (
        (
            "projects.create_task",
            "Create a project task. Requires approval.",
            CreateTaskInput,
            create_task,
        ),
        (
            "projects.update_task",
            "Update a project task. Requires approval.",
            UpdateTaskInput,
            update_task,
        ),
        ("projects.move_task", "Move a project task. Requires approval.", MoveTaskInput, move_task),
    ):
        registry.register(
            ToolDefinition(
                identifier=identifier,
                version=1,
                description=description,
                required_permissions=_WRITE,
                side_effect=ToolSideEffect.DATA_MODIFYING,
                approval_requirement=ApprovalRequirement.ALWAYS,
                audit_policy=ToolAuditPolicy.FULL,
                idempotent=True,
            ),
            input_model=input_model,
            output_model=TaskOutput,
            handler=handler,
        )
