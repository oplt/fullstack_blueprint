from datetime import date, timedelta

from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.core.pagination import DEFAULT_PAGE_LIMIT
from backend.modules.identity.models import User
from backend.modules.identity.public import UserSummary, user_summary
from backend.modules.projects.models import Project, ProjectMember, ProjectTask


class ProjectsRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create(self, owner_id: str, name: str, description: str | None) -> Project:
        project = Project(owner_id=owner_id, name=name, description=description)
        self.db.add(project)
        await self.db.flush()
        self.db.add(ProjectMember(project_id=project.id, user_id=owner_id, role="owner"))
        await self.db.flush()
        return project

    async def list_accessible_by_user(
        self,
        user_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[Project], int]:
        total = int(
            await self.db.scalar(
                select(func.count())
                .select_from(ProjectMember)
                .where(ProjectMember.user_id == user_id)
            )
            or 0
        )
        result = await self.db.execute(
            select(Project)
            .join(ProjectMember, ProjectMember.project_id == Project.id)
            .where(ProjectMember.user_id == user_id)
            .order_by(Project.created_at.desc(), Project.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(result.scalars().all()), total

    async def get_by_id_for_user(self, project_id: str, user_id: str) -> Project | None:
        result = await self.db.execute(
            select(Project)
            .join(ProjectMember, ProjectMember.project_id == Project.id)
            .where(
                Project.id == project_id,
                ProjectMember.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def filter_accessible_project_ids(
        self,
        user_id: str,
        project_ids: set[str],
    ) -> set[str]:
        if not project_ids:
            return set()
        result = await self.db.execute(
            select(Project.id)
            .join(ProjectMember, ProjectMember.project_id == Project.id)
            .where(
                Project.id.in_(project_ids),
                ProjectMember.user_id == user_id,
            )
        )
        return set(result.scalars().all())

    async def accessible_project_count(self, user_id: str) -> int:
        return int(
            await self.db.scalar(
                select(func.count())
                .select_from(ProjectMember)
                .where(ProjectMember.user_id == user_id)
            )
            or 0
        )

    async def get_membership(self, project_id: str, user_id: str) -> ProjectMember | None:
        result = await self.db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_members_with_users(
        self, project_id: str, *, limit: int, offset: int
    ) -> tuple[list[tuple[ProjectMember, UserSummary]], int]:
        # Deliberate persistence-level join for an authorized member read model.
        total = int(
            await self.db.scalar(
                select(func.count())
                .select_from(ProjectMember)
                .where(ProjectMember.project_id == project_id)
            )
            or 0
        )
        result = await self.db.execute(
            select(ProjectMember, User)
            .join(User, User.id == ProjectMember.user_id)
            .where(ProjectMember.project_id == project_id)
            .order_by(ProjectMember.created_at.asc(), ProjectMember.user_id.asc())
            .offset(offset)
            .limit(limit)
        )
        return [(member, user_summary(user)) for member, user in result.tuples().all()], total

    async def filter_project_member_ids(self, project_id: str, user_ids: set[str]) -> set[str]:
        if not user_ids:
            return set()
        result = await self.db.scalars(
            select(ProjectMember.user_id).where(
                ProjectMember.project_id == project_id, ProjectMember.user_id.in_(user_ids)
            )
        )
        return set(result.all())

    async def list_member_ids(self, project_id: str) -> list[str]:
        result = await self.db.scalars(
            select(ProjectMember.user_id).where(ProjectMember.project_id == project_id)
        )
        return list(result.all())

    async def lock_task_ordering(self, project_id: str) -> None:
        await self.db.execute(select(Project.id).where(Project.id == project_id).with_for_update())

    async def add_member(self, project_id: str, user_id: str, role: str) -> ProjectMember:
        member = ProjectMember(project_id=project_id, user_id=user_id, role=role)
        self.db.add(member)
        await self.db.flush()
        return member

    async def delete_member(self, member: ProjectMember) -> None:
        await self.db.delete(member)
        await self.db.flush()

    async def get_task_by_id(self, project_id: str, task_id: str) -> ProjectTask | None:
        result = await self.db.execute(
            select(ProjectTask).where(
                ProjectTask.id == task_id,
                ProjectTask.project_id == project_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_tasks_with_assignees(
        self,
        project_id: str,
        *,
        limit: int | None = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[tuple[ProjectTask, UserSummary | None]], int]:
        assignee = aliased(User)
        status_order = case(
            (ProjectTask.status == "backlog", 0),
            (ProjectTask.status == "todo", 1),
            (ProjectTask.status == "in_progress", 2),
            (ProjectTask.status == "review", 3),
            (ProjectTask.status == "done", 4),
            else_=99,
        )
        total = int(
            await self.db.scalar(
                select(func.count())
                .select_from(ProjectTask)
                .where(ProjectTask.project_id == project_id)
            )
            or 0
        )
        stmt = (
            select(ProjectTask, assignee)
            .outerjoin(assignee, ProjectTask.assignee_id == assignee.id)
            .where(ProjectTask.project_id == project_id)
            .order_by(status_order, ProjectTask.position.asc(), ProjectTask.created_at.asc())
        )
        if limit is not None:
            stmt = stmt.offset(offset).limit(limit)
        result = await self.db.execute(stmt)
        return [
            (task, user_summary(user) if user is not None else None)
            for task, user in result.tuples().all()
        ], total

    async def get_task_with_assignee(
        self,
        project_id: str,
        task_id: str,
    ) -> tuple[ProjectTask, UserSummary | None] | None:
        assignee = aliased(User)
        result = await self.db.execute(
            select(ProjectTask, assignee)
            .outerjoin(assignee, ProjectTask.assignee_id == assignee.id)
            .where(
                ProjectTask.project_id == project_id,
                ProjectTask.id == task_id,
            )
        )
        row = result.tuples().first()
        if row is None:
            return None
        task, user = row
        return task, user_summary(user) if user is not None else None

    async def get_next_task_position(self, project_id: str, status: str) -> int:
        max_position = await self.db.scalar(
            select(func.max(ProjectTask.position)).where(
                ProjectTask.project_id == project_id,
                ProjectTask.status == status,
            )
        )
        return 0 if max_position is None else int(max_position) + 1

    async def shift_task_positions(
        self,
        project_id: str,
        status: str,
        *,
        start: int,
        delta: int,
        end: int | None = None,
    ) -> None:
        stmt = update(ProjectTask).where(
            ProjectTask.project_id == project_id,
            ProjectTask.status == status,
            ProjectTask.position >= start,
        )
        if end is not None:
            stmt = stmt.where(ProjectTask.position <= end)
        await self.db.execute(stmt.values(position=ProjectTask.position + delta))

    async def task_summary(self, project_id: str) -> dict:
        today = date.today()
        week = today + timedelta(days=7)
        is_open = ProjectTask.status != "done"
        result = await self.db.execute(
            select(
                ProjectTask.status,
                func.count().label("total"),
                func.count().filter(is_open, ProjectTask.due_date < today).label("overdue"),
                func.count()
                .filter(is_open, ProjectTask.due_date >= today, ProjectTask.due_date <= week)
                .label("upcoming"),
                func.count()
                .filter(is_open, ProjectTask.priority.in_(("high", "urgent")))
                .label("high_priority"),
            )
            .where(ProjectTask.project_id == project_id)
            .group_by(ProjectTask.status)
        )
        rows = result.all()
        return {
            "total": sum(row.total for row in rows),
            "by_status": {str(row.status): int(row.total) for row in rows},
            "overdue": sum(row.overdue for row in rows),
            "upcoming_7_days": sum(row.upcoming for row in rows),
            "high_priority_open": sum(row.high_priority for row in rows),
        }

    async def create_task(
        self,
        project_id: str,
        title: str,
        description: str | None,
        status: str,
        priority: str,
        due_date,
        assignee_id: str | None,
        position: int,
    ) -> ProjectTask:
        task = ProjectTask(
            project_id=project_id,
            title=title,
            description=description,
            status=status,
            priority=priority,
            due_date=due_date,
            assignee_id=assignee_id,
            position=position,
        )
        self.db.add(task)
        await self.db.flush()
        return task

    async def delete_task(self, task: ProjectTask) -> None:
        await self.db.delete(task)
        await self.db.flush()

    async def list_tasks_due_for_user(
        self,
        user_id: str,
        start_date: date,
        end_date: date,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[tuple[ProjectTask, Project]]:
        stmt = (
            select(ProjectTask, Project)
            .join(Project, ProjectTask.project_id == Project.id)
            .where(
                ProjectTask.due_date.is_not(None),
                ProjectTask.due_date >= start_date,
                ProjectTask.due_date <= end_date,
                ProjectTask.project_id.in_(
                    select(ProjectMember.project_id).where(ProjectMember.user_id == user_id)
                ),
            )
            .order_by(
                ProjectTask.due_date.asc(),
                ProjectTask.created_at.asc(),
                ProjectTask.id.asc(),
            )
        )
        if limit is not None:
            stmt = stmt.offset(offset).limit(limit)
        result = await self.db.execute(stmt)
        return list(result.tuples().all())

    async def count_tasks_due_for_user(self, user_id: str, start_date: date, end_date: date) -> int:
        return int(
            await self.db.scalar(
                select(func.count())
                .select_from(ProjectTask)
                .where(
                    ProjectTask.due_date >= start_date,
                    ProjectTask.due_date <= end_date,
                    ProjectTask.project_id.in_(
                        select(ProjectMember.project_id).where(ProjectMember.user_id == user_id)
                    ),
                )
            )
            or 0
        )
