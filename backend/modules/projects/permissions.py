from __future__ import annotations

from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.projects.errors import ProjectError, ProjectErrorCode
from backend.modules.projects.repository import ProjectsRepository


class ProjectAccessPort(Protocol):
    async def ensure_project_access(self, user_id: str, project_id: str) -> None: ...

    async def has_project_access(self, project_id: str, user_id: str) -> bool: ...

    async def filter_accessible_project_ids(
        self,
        user_id: str,
        project_ids: set[str],
    ) -> set[str]: ...


class SqlAlchemyProjectAccessPort:
    def __init__(self, db: AsyncSession):
        self._repo = ProjectsRepository(db)

    async def ensure_project_access(self, user_id: str, project_id: str) -> None:
        if not await self.has_project_access(project_id, user_id):
            raise ProjectError(ProjectErrorCode.PROJECT_ACCESS_DENIED)

    async def has_project_access(self, project_id: str, user_id: str) -> bool:
        return await self._repo.get_by_id_for_user(project_id, user_id) is not None

    async def filter_accessible_project_ids(
        self,
        user_id: str,
        project_ids: set[str],
    ) -> set[str]:
        return await self._repo.filter_accessible_project_ids(user_id, project_ids)
