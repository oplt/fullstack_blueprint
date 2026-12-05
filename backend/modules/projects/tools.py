"""Module-owned project tools registered in the shared TypedToolRegistry."""

from __future__ import annotations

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
)
from backend.modules.projects.service import ProjectsService


class ListProjectsInput(BaseModel):
    limit: int = Field(default=20, ge=1, le=50)


class ProjectRefInput(BaseModel):
    project_id: str = Field(min_length=1, max_length=64)


class CreateProjectInput(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)


class ListTasksInput(ProjectRefInput):
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class TaskRefInput(ProjectRefInput):
    task_id: str = Field(min_length=1, max_length=64)


class CreateTaskInput(ProjectTaskCreate):
    project_id: str = Field(min_length=1, max_length=64)


class UpdateTaskInput(ProjectTaskUpdate):
    project_id: str = Field(min_length=1, max_length=64)
    task_id: str = Field(min_length=1, max_length=64)


class MoveTaskInput(ProjectTaskMoveRequest):
    project_id: str = Field(min_length=1, max_length=64)


class ProjectListOutput(BaseModel):
    projects: list[dict]


class CreatedProjectOutput(BaseModel):
    project: dict


class ProjectOutput(BaseModel):
    project: dict


class TaskListOutput(BaseModel):
    tasks: list[dict]
    total: int = 0
    returned: int = 0
    truncated: bool = False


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
    """Return a session, actor and whether this call owns/closes the session.

    A durable ledger binds its transaction to ``context.db`` so a mutating tool
    and its execution record commit together. Projects are personal-only until
    real organization projects exist, so every handler fails closed in an
    organization scope even if discovery omitted the tool.
    """

    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.identity.repository import IdentityRepository  # noqa: PLC0415

    if context.organization_id is not None:
        raise ToolExecutionDenied("Projects are personal-only in organization scope")
    if context.db is not None:
        user = await IdentityRepository(context.db).get_user_by_id(context.user_id)
        if user is None:
            raise ToolExecutionDenied("Authenticated user not found")
        return context.db, user, False
    db = SessionLocal()
    user = await IdentityRepository(db).get_user_by_id(context.user_id)
    if user is None:
        await db.close()
        raise ToolExecutionDenied("Authenticated user not found")
    return db, user, True


async def _close_if_owned(db, owns_session: bool) -> None:
    if owns_session:
        await db.close()


async def list_projects(payload: ListProjectsInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, _user, owns_session = await _actor(_context)
    try:
        projects, _total = await ProjectsService(db).list_projects(
            _context.user_id, limit=payload.limit, offset=0
        )
        return ProjectListOutput(projects=[project.model_dump(mode="json") for project in projects])
    finally:
        await _close_if_owned(db, owns_session)


async def create_project(payload: CreateProjectInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, actor, owns_session = await _actor(_context)
    try:
        project = await ProjectsService(db).create_project(
            actor.id,
            payload.name.strip(),
            payload.description,
            commit=_context.db is None,
        )
        return CreatedProjectOutput(
            project={
                "id": project.id,
                "name": project.name,
                "description": project.description,
            }
        )
    finally:
        await _close_if_owned(db, owns_session)


async def get_project(payload: ProjectRefInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, _user, owns_session = await _actor(_context)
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
        await _close_if_owned(db, owns_session)


async def list_tasks(payload: ListTasksInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, _user, owns_session = await _actor(_context)
    try:
        tasks, total = await ProjectsService(db).list_tasks(
            _context.user_id, payload.project_id, limit=payload.limit, offset=payload.offset
        )
        items = [_task_dict(task, assignee) for task, assignee in tasks]
        return TaskListOutput(
            tasks=items,
            total=total,
            returned=len(items),
            truncated=total > payload.offset + len(items),
        )
    finally:
        await _close_if_owned(db, owns_session)


async def get_task(payload: TaskRefInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, _user, owns_session = await _actor(_context)
    try:
        service = ProjectsService(db)
        await service.get_project(_context.user_id, payload.project_id)
        task = await service.repo.get_task_with_assignee(payload.project_id, payload.task_id)
        if task is None:
            raise ToolExecutionDenied("Task not found")
        return TaskOutput(task=_task_dict(task[0], task[1]))
    finally:
        await _close_if_owned(db, owns_session)


async def create_task(payload: CreateTaskInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, actor, owns_session = await _actor(_context)
    try:
        task, assignee = await ProjectsService(db).create_task(
            _context.user_id,
            actor,
            payload.project_id,
            ProjectTaskCreate.model_validate(payload.model_dump(exclude={"project_id"})),
            commit=_context.db is None,
        )
        return TaskOutput(task=_task_dict(task, assignee))
    finally:
        await _close_if_owned(db, owns_session)


async def update_task(payload: UpdateTaskInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, actor, owns_session = await _actor(_context)
    try:
        changes = payload.model_dump(
            exclude_unset=True,
            exclude={"project_id", "task_id"},
        )
        task, assignee = await ProjectsService(db).update_task(
            _context.user_id,
            actor,
            payload.project_id,
            payload.task_id,
            ProjectTaskUpdate.model_validate(changes),
            commit=_context.db is None,
        )
        return TaskOutput(task=_task_dict(task, assignee))
    finally:
        await _close_if_owned(db, owns_session)


async def move_task(payload: MoveTaskInput, _context):
    if not settings.PROJECTS_ENABLED:
        raise ToolExecutionDenied("Projects are disabled")
    db, actor, owns_session = await _actor(_context)
    try:
        rows = await ProjectsService(db).move_task(
            _context.user_id,
            actor,
            payload.project_id,
            ProjectTaskMoveRequest(
                task_id=payload.task_id,
                status=payload.status,
                before_task_id=payload.before_task_id,
            ),
            commit=_context.db is None,
        )
        for task, assignee in rows:
            if task.id == payload.task_id:
                return TaskOutput(task=_task_dict(task, assignee))
        raise ToolExecutionDenied("Moved task was not found")
    finally:
        await _close_if_owned(db, owns_session)


_READ = frozenset({"ai.tool.read"})
_WRITE = frozenset({"ai.tool.write"})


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
            "projects.create",
            "Create a project. Requires approval.",
            CreateProjectInput,
            create_project,
        ),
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
                idempotent=False,
            ),
            input_model=input_model,
            output_model=TaskOutput,
            handler=handler,
        )
