"""Translate project application failures into the existing HTTP contract."""

from fastapi import FastAPI, Request

from backend.core.api_contracts import problem_response
from backend.modules.projects.errors import ProjectError, ProjectErrorCode

PROJECT_HTTP_STATUS: dict[ProjectErrorCode, int] = {
    ProjectErrorCode.PROJECT_NOT_FOUND: 404,
    ProjectErrorCode.PROJECT_ACCESS_DENIED: 403,
    ProjectErrorCode.TASK_NOT_FOUND: 404,
    ProjectErrorCode.MEMBER_NOT_FOUND: 404,
    ProjectErrorCode.PROJECT_MEMBER_NOT_FOUND: 404,
    ProjectErrorCode.ASSIGNEE_NOT_FOUND: 404,
    ProjectErrorCode.ANCHOR_TASK_NOT_FOUND: 404,
    ProjectErrorCode.ASSIGNEE_NOT_MEMBER: 422,
    ProjectErrorCode.EDITOR_REQUIRED: 403,
    ProjectErrorCode.OWNER_REQUIRED: 403,
    ProjectErrorCode.OWNER_ROLE_IMMUTABLE: 400,
    ProjectErrorCode.OWNER_CANNOT_BE_REMOVED: 400,
    ProjectErrorCode.TASK_CANNOT_PRECEDE_SELF: 400,
    ProjectErrorCode.CREATED_TASK_RELOAD_FAILED: 500,
    ProjectErrorCode.UPDATED_TASK_RELOAD_FAILED: 500,
    ProjectErrorCode.MOVED_TASK_RELOAD_FAILED: 500,
}


def register_project_exception_handler(app: FastAPI) -> None:
    @app.exception_handler(ProjectError)
    async def project_error_handler(request: Request, exc: ProjectError):
        return problem_response(
            request,
            status=PROJECT_HTTP_STATUS[exc.code],
            title="HTTP error",
            detail=str(exc),
        )
