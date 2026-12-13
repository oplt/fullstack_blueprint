from typing import cast

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.core.pagination import (
    PaginatedResponse,
    PaginationParams,
    paginated_response,
    pagination_params,
)
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal, UserSummary, user_summary
from backend.modules.projects.models import Project, ProjectTask
from backend.modules.projects.schemas import (
    ProjectCreate,
    ProjectMemberCreate,
    ProjectMemberResponse,
    ProjectResponse,
    ProjectTaskAssigneeResponse,
    ProjectTaskCreate,
    ProjectTaskMoveRequest,
    ProjectTaskResponse,
    ProjectTaskSummaryResponse,
    ProjectTaskUpdate,
    TaskPriority,
    TaskStatus,
)
from backend.modules.projects.service import ProjectsService

router = APIRouter()


def _project_to_response(project: Project) -> ProjectResponse:
    return ProjectResponse(
        id=project.id,
        name=project.name,
        description=project.description,
        created_at=project.created_at,
    )


def _task_to_response(task: ProjectTask, assignee: UserSummary | None) -> ProjectTaskResponse:
    return ProjectTaskResponse(
        id=task.id,
        project_id=task.project_id,
        title=task.title,
        description=task.description,
        status=cast(TaskStatus, task.status),
        priority=cast(TaskPriority, task.priority),
        due_date=task.due_date,
        position=task.position,
        assignee=(
            ProjectTaskAssigneeResponse(
                id=assignee.id,
                email=assignee.email,
                full_name=assignee.full_name,
            )
            if assignee
            else None
        ),
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


@router.get("", response_model=PaginatedResponse[ProjectResponse])
async def list_projects(
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    service = ProjectsService(db)
    projects, total = await service.list_projects(
        current_user.id, limit=pagination.limit, offset=pagination.offset
    )
    return paginated_response(
        projects,
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("", response_model=ProjectResponse, status_code=201)
async def create_project(
    payload: ProjectCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    service = ProjectsService(db)
    project = await service.create_project(current_user.id, payload.name, payload.description)
    return _project_to_response(project)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    service = ProjectsService(db)
    project = await service.get_project(current_user.id, project_id)
    return _project_to_response(project)


@router.get("/{project_id}/members", response_model=PaginatedResponse[ProjectMemberResponse])
async def list_project_members(
    project_id: str,
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    members, total = await ProjectsService(db).list_members(
        current_user.id, project_id, limit=pagination.limit, offset=pagination.offset
    )
    return paginated_response(
        members, total=total, limit=pagination.limit, offset=pagination.offset
    )


@router.put("/{project_id}/members/{member_user_id}", response_model=ProjectMemberResponse)
async def add_or_update_project_member(
    project_id: str,
    member_user_id: str,
    payload: ProjectMemberCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    if payload.user_id != member_user_id:
        raise HTTPException(status_code=422, detail="Member ID must match the request path")
    return await ProjectsService(db).add_or_update_member(current_user.id, project_id, payload)


@router.delete("/{project_id}/members/{member_user_id}", status_code=204)
async def remove_project_member(
    project_id: str,
    member_user_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    await ProjectsService(db).remove_member(current_user.id, project_id, member_user_id)


@router.get("/{project_id}/tasks", response_model=PaginatedResponse[ProjectTaskResponse])
async def list_project_tasks(
    project_id: str,
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    service = ProjectsService(db)
    tasks, total = await service.list_tasks(
        current_user.id,
        project_id,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return paginated_response(
        [_task_to_response(task, assignee) for task, assignee in tasks],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/{project_id}/task-summary", response_model=ProjectTaskSummaryResponse)
async def get_project_task_summary(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    return await ProjectsService(db).task_summary(current_user.id, project_id)


@router.post("/{project_id}/tasks", response_model=ProjectTaskResponse, status_code=201)
async def create_project_task(
    project_id: str,
    payload: ProjectTaskCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    service = ProjectsService(db)
    task, assignee = await service.create_task(
        current_user.id, user_summary(current_user), project_id, payload
    )
    return _task_to_response(task, assignee)


@router.patch("/{project_id}/tasks/{task_id}", response_model=ProjectTaskResponse)
async def update_project_task(
    project_id: str,
    task_id: str,
    payload: ProjectTaskUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    service = ProjectsService(db)
    task, assignee = await service.update_task(
        current_user.id,
        user_summary(current_user),
        project_id,
        task_id,
        payload,
    )
    return _task_to_response(task, assignee)


@router.delete("/{project_id}/tasks/{task_id}", status_code=204)
async def delete_project_task(
    project_id: str,
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    service = ProjectsService(db)
    await service.delete_task(current_user.id, project_id, task_id)


@router.put("/{project_id}/tasks/move", response_model=ProjectTaskResponse)
async def move_project_task(
    project_id: str,
    payload: ProjectTaskMoveRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    service = ProjectsService(db)
    task, assignee = await service.move_task(
        current_user.id, user_summary(current_user), project_id, payload
    )
    return _task_to_response(task, assignee)
