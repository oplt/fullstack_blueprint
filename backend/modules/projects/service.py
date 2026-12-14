import asyncio
import logging
from datetime import date
from typing import cast

from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.pagination import DEFAULT_PAGE_LIMIT
from backend.core.resource_cache import (
    get_cached_model_list,
    set_cached_model_list,
)
from backend.modules.calendar.cache import invalidate_calendar_cache
from backend.modules.identity.public import UserSummary, get_active_user
from backend.modules.notifications.public import record_in_app_notification
from backend.modules.projects.cache import invalidate_project_list_cache, project_list_cache_key
from backend.modules.projects.errors import ProjectError, ProjectErrorCode
from backend.modules.projects.models import Project, ProjectTask
from backend.modules.projects.repository import ProjectsRepository
from backend.modules.projects.schemas import (
    ProjectMemberCreate,
    ProjectMemberResponse,
    ProjectResponse,
    ProjectRole,
    ProjectTaskCreate,
    ProjectTaskMoveRequest,
    ProjectTaskUpdate,
)

logger = logging.getLogger(__name__)


class ProjectsService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = ProjectsRepository(db)

    async def create_project(
        self,
        owner_id: str,
        name: str,
        description: str | None,
        *,
        commit: bool = True,
    ) -> Project:
        project = await self.repo.create(owner_id, name, description)
        if commit:
            await self.db.refresh(project)
            await self.db.commit()
            logger.info("project_created", extra={"event": "project_created", "outcome": "success"})
            await invalidate_project_list_cache(owner_id)
        else:
            await self.db.flush()
        return project

    async def list_projects(
        self,
        user_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[ProjectResponse], int]:
        cache_key = project_list_cache_key(user_id, limit, offset)
        cached = await get_cached_model_list(cache_key, ProjectResponse)
        if cached is not None:
            items, total = cached
            ids = {item.id for item in items}
            if (
                await self.repo.accessible_project_count(user_id) == total
                and await self.repo.filter_accessible_project_ids(user_id, ids) == ids
            ):
                return cached

        projects, total = await self.repo.list_accessible_by_user(
            user_id, limit=limit, offset=offset
        )
        items = [
            ProjectResponse(
                id=project.id,
                name=project.name,
                description=project.description,
                created_at=project.created_at,
            )
            for project in projects
        ]
        await set_cached_model_list(
            cache_key,
            items,
            total=total,
            ttl_seconds=settings.CACHE_PROJECT_LIST_TTL_SECONDS,
        )
        return items, total

    async def get_project(self, user_id: str, project_id: str) -> Project:
        return await self._require_project(user_id, project_id)

    async def get_task(self, user_id: str, project_id: str, task_id: str) -> ProjectTask:
        project = await self._require_project(user_id, project_id)
        task = await self.repo.get_task_by_id(project.id, task_id)
        if task is None:
            raise ProjectError(ProjectErrorCode.TASK_NOT_FOUND)
        return task

    async def list_members(
        self, user_id: str, project_id: str, *, limit: int, offset: int
    ) -> tuple[list[ProjectMemberResponse], int]:
        project = await self._require_project(user_id, project_id)
        rows, total = await self.repo.list_members_with_users(
            project.id, limit=limit, offset=offset
        )
        return [
            ProjectMemberResponse(
                user_id=user.id,
                email=user.email,
                full_name=user.full_name,
                role=cast(ProjectRole, member.role),
            )
            for member, user in rows
        ], total

    async def filter_member_ids(
        self, user_id: str, project_id: str, candidates: set[str]
    ) -> set[str]:
        project = await self._require_project(user_id, project_id)
        return await self.repo.filter_project_member_ids(project.id, candidates)

    async def add_or_update_member(
        self,
        user_id: str,
        project_id: str,
        payload: ProjectMemberCreate,
    ) -> ProjectMemberResponse:
        project = await self._require_project_owner(user_id, project_id)
        member_user = await get_active_user(self.db, payload.user_id)
        if not member_user:
            raise ProjectError(ProjectErrorCode.MEMBER_NOT_FOUND)
        member = await self.repo.get_membership(project.id, member_user.id)
        if member:
            if member.role == "owner":
                raise ProjectError(ProjectErrorCode.OWNER_ROLE_IMMUTABLE)
            member.role = payload.role
            await self.db.flush()
        else:
            member = await self.repo.add_member(project.id, member_user.id, payload.role)
        await self.db.commit()
        logger.info(
            "project_membership_changed",
            extra={"event": "project_membership_changed", "outcome": "success"},
        )
        await self._invalidate_task_view_caches(user_id, member_user.id)
        return ProjectMemberResponse(
            user_id=member_user.id,
            email=member_user.email,
            full_name=member_user.full_name,
            role=cast(ProjectRole, member.role),
        )

    async def remove_member(self, user_id: str, project_id: str, member_user_id: str) -> None:
        project = await self._require_project_owner(user_id, project_id)
        member = await self.repo.get_membership(project.id, member_user_id)
        if not member:
            raise ProjectError(ProjectErrorCode.PROJECT_MEMBER_NOT_FOUND)
        if member.role == "owner":
            raise ProjectError(ProjectErrorCode.OWNER_CANNOT_BE_REMOVED)
        await self.repo.delete_member(member)
        await self.db.commit()
        logger.info(
            "project_membership_removed",
            extra={"event": "project_membership_removed", "outcome": "success"},
        )
        await self._invalidate_task_view_caches(user_id, member_user_id)

    async def list_tasks(
        self,
        user_id: str,
        project_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[tuple[ProjectTask, UserSummary | None]], int]:
        project = await self._require_project(user_id, project_id)
        return await self.repo.list_tasks_with_assignees(project.id, limit=limit, offset=offset)

    async def task_summary(self, user_id: str, project_id: str) -> dict:
        project = await self._require_project(user_id, project_id)
        return await self.repo.task_summary(project.id)

    async def create_task(
        self,
        user_id: str,
        actor: UserSummary,
        project_id: str,
        payload: ProjectTaskCreate,
        *,
        commit: bool = True,
    ) -> tuple[ProjectTask, UserSummary | None]:
        project = await self._require_project_editor(user_id, project_id)
        await self.repo.lock_task_ordering(project.id)
        assignee = await self._require_assignee(project.id, payload.assignee_id)
        position = await self.repo.get_next_task_position(project.id, payload.status)
        task = await self.repo.create_task(
            project_id=project.id,
            title=payload.title,
            description=payload.description,
            status=payload.status,
            priority=payload.priority,
            due_date=payload.due_date,
            assignee_id=assignee.id if assignee else None,
            position=position,
        )

        await self._notify_assignment(project, task, actor, None, assignee)
        await self._notify_due_date_change(project, task, actor, None, assignee)

        await self.db.flush()
        task_row = await self.repo.get_task_with_assignee(project.id, task.id)
        if not task_row:
            raise ProjectError(ProjectErrorCode.CREATED_TASK_RELOAD_FAILED)
        if commit:
            await self.db.commit()
            logger.info("task_created", extra={"event": "task_created", "outcome": "success"})
            await self._invalidate_project_view_caches(project.id)
        return task_row

    async def update_task(  # noqa: C901
        self,
        user_id: str,
        actor: UserSummary,
        project_id: str,
        task_id: str,
        payload: ProjectTaskUpdate,
        *,
        commit: bool = True,
    ) -> tuple[ProjectTask, UserSummary | None]:
        project = await self._require_project_editor(user_id, project_id)
        await self.repo.lock_task_ordering(project.id)
        task = await self.repo.get_task_by_id(project.id, task_id)
        if not task:
            raise ProjectError(ProjectErrorCode.TASK_NOT_FOUND)

        fields_set = payload.model_fields_set
        previous_status = task.status
        previous_due_date = task.due_date
        previous_assignee_id = task.assignee_id

        if "title" in fields_set:
            task.title = payload.title or task.title
        if "description" in fields_set:
            task.description = payload.description
        if "priority" in fields_set and payload.priority is not None:
            task.priority = payload.priority
        if "due_date" in fields_set:
            task.due_date = payload.due_date

        assignee = None
        if "assignee_id" in fields_set:
            assignee = await self._require_assignee(project.id, payload.assignee_id)
            task.assignee_id = assignee.id if assignee else None
        elif task.assignee_id:
            assignee = await get_active_user(self.db, task.assignee_id)

        if "status" in fields_set and payload.status is not None and payload.status != task.status:
            previous_position = task.position
            next_position = await self.repo.get_next_task_position(project.id, payload.status)
            task.position = -1
            await self.db.flush()
            await self.repo.shift_task_positions(
                project.id, previous_status, start=previous_position + 1, delta=-1
            )
            await self.repo.shift_task_positions(
                project.id, payload.status, start=next_position, delta=1
            )
            task.status = payload.status
            task.position = next_position
        await self._notify_assignment(project, task, actor, previous_assignee_id, assignee)
        await self._notify_due_date_change(project, task, actor, previous_due_date, assignee)
        await self._notify_status_change(project, task, actor, previous_status)

        await self.db.flush()
        task_row = await self.repo.get_task_with_assignee(project.id, task.id)
        if not task_row:
            raise ProjectError(ProjectErrorCode.UPDATED_TASK_RELOAD_FAILED)
        if commit:
            await self.db.commit()
            logger.info("task_updated", extra={"event": "task_updated", "outcome": "success"})
            await self._invalidate_project_view_caches(project.id)
        return task_row

    async def delete_task(self, user_id: str, project_id: str, task_id: str) -> None:
        project = await self._require_project_editor(user_id, project_id)
        await self.repo.lock_task_ordering(project.id)
        task = await self.repo.get_task_by_id(project.id, task_id)
        if not task:
            raise ProjectError(ProjectErrorCode.TASK_NOT_FOUND)

        await self.repo.delete_task(task)
        await self.repo.shift_task_positions(
            project.id, task.status, start=task.position + 1, delta=-1
        )
        await self.db.commit()
        logger.info("task_deleted", extra={"event": "task_deleted", "outcome": "success"})
        await self._invalidate_project_view_caches(project.id)

    async def move_task(
        self,
        user_id: str,
        actor: UserSummary,
        project_id: str,
        payload: ProjectTaskMoveRequest,
        *,
        commit: bool = True,
    ) -> tuple[ProjectTask, UserSummary | None]:
        project = await self._require_project_editor(user_id, project_id)
        await self.repo.lock_task_ordering(project.id)
        task = await self.repo.get_task_by_id(project.id, payload.task_id)
        if not task:
            raise ProjectError(ProjectErrorCode.TASK_NOT_FOUND)

        previous_status = task.status

        previous_position = task.position
        if payload.before_task_id:
            if payload.before_task_id == task.id:
                raise ProjectError(ProjectErrorCode.TASK_CANNOT_PRECEDE_SELF)
            anchor = await self.repo.get_task_by_id(project.id, payload.before_task_id)
            if anchor is None or anchor.status != payload.status:
                raise ProjectError(ProjectErrorCode.ANCHOR_TASK_NOT_FOUND)
            target_position = anchor.position
        else:
            target_position = await self.repo.get_next_task_position(project.id, payload.status)

        task.position = -1
        await self.db.flush()
        await self.repo.shift_task_positions(
            project.id, previous_status, start=previous_position + 1, delta=-1
        )
        if previous_status == payload.status and target_position > previous_position:
            target_position -= 1
        await self.repo.shift_task_positions(
            project.id, payload.status, start=target_position, delta=1
        )
        task.status = payload.status
        task.position = target_position

        await self.db.flush()
        if previous_status != payload.status:
            await self._notify_status_change(project, task, actor, previous_status)

        await self.db.flush()
        task_row = await self.repo.get_task_with_assignee(project.id, task.id)
        if not task_row:
            raise ProjectError(ProjectErrorCode.MOVED_TASK_RELOAD_FAILED)
        if commit:
            await self.db.commit()
            logger.info("task_moved", extra={"event": "task_moved", "outcome": "success"})
            await self._invalidate_project_view_caches(project.id)
        return task_row

    async def _require_project(self, user_id: str, project_id: str) -> Project:
        project = await self.repo.get_by_id_for_user(project_id, user_id)
        if not project:
            raise ProjectError(ProjectErrorCode.PROJECT_NOT_FOUND)
        return project

    async def _require_project_editor(self, user_id: str, project_id: str) -> Project:
        project = await self._require_project(user_id, project_id)
        membership = await self.repo.get_membership(project.id, user_id)
        if not membership or membership.role not in {"owner", "editor"}:
            raise ProjectError(ProjectErrorCode.EDITOR_REQUIRED)
        return project

    async def _require_project_owner(self, user_id: str, project_id: str) -> Project:
        project = await self._require_project(user_id, project_id)
        membership = await self.repo.get_membership(project.id, user_id)
        if not membership or membership.role != "owner":
            raise ProjectError(ProjectErrorCode.OWNER_REQUIRED)
        return project

    async def _require_assignee(
        self, project_id: str, assignee_id: str | None
    ) -> UserSummary | None:
        if not assignee_id:
            return None
        assignee = await get_active_user(self.db, assignee_id)
        if not assignee:
            raise ProjectError(ProjectErrorCode.ASSIGNEE_NOT_FOUND)
        if not await self.repo.get_membership(project_id, assignee.id):
            raise ProjectError(ProjectErrorCode.ASSIGNEE_NOT_MEMBER)
        return assignee

    async def _invalidate_project_view_caches(self, project_id: str) -> None:
        user_ids = await self.repo.list_member_ids(project_id)
        await self._invalidate_task_view_caches(*user_ids)

    @staticmethod
    async def _invalidate_task_view_caches(*user_ids: str | None) -> None:
        affected_users = {user_id for user_id in user_ids if user_id}
        await asyncio.gather(
            *[
                operation(user_id)
                for user_id in affected_users
                for operation in (invalidate_calendar_cache, invalidate_project_list_cache)
            ]
        )

    async def _notify_assignment(
        self,
        project: Project,
        task: ProjectTask,
        actor: UserSummary,
        previous_assignee_id: str | None,
        assignee: UserSummary | None,
    ) -> None:
        if not assignee or assignee.id in (previous_assignee_id, actor.id):
            return

        await record_in_app_notification(
            self.db,
            user_id=assignee.id,
            notification_type="task_assigned",
            title=f"Task assigned: {task.title}",
            body=(
                f"{self._actor_label(actor)} assigned you the task "
                f'"{task.title}" in project "{project.name}".'
            ),
        )

    async def _notify_due_date_change(
        self,
        project: Project,
        task: ProjectTask,
        actor: UserSummary,
        previous_due_date: date | None,
        assignee: UserSummary | None,
    ) -> None:
        if (
            not assignee
            or assignee.id == actor.id
            or task.due_date is None
            or task.due_date == previous_due_date
        ):
            return

        await record_in_app_notification(
            self.db,
            user_id=assignee.id,
            notification_type="task_due_date_updated",
            title=f"Due date updated: {task.title}",
            body=(
                f'{self._actor_label(actor)} set the due date for "{task.title}" '
                f'to {task.due_date.isoformat()} in project "{project.name}".'
            ),
        )

    async def _notify_status_change(
        self,
        project: Project,
        task: ProjectTask,
        actor: UserSummary,
        previous_status: str,
    ) -> None:
        if task.status == previous_status or project.owner_id == actor.id:
            return

        if task.status not in {"review", "done"}:
            return

        target_label = "review" if task.status == "review" else "done"
        await record_in_app_notification(
            self.db,
            user_id=project.owner_id,
            notification_type="task_status_changed",
            title=f"Task moved to {target_label}: {task.title}",
            body=(
                f'{self._actor_label(actor)} moved "{task.title}" to {target_label} '
                f'in project "{project.name}".'
            ),
        )

    @staticmethod
    def _actor_label(actor: UserSummary) -> str:
        return actor.full_name or actor.email
