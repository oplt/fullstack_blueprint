"""Project use-case errors independent of HTTP and worker transports."""

from enum import StrEnum


class ProjectErrorCode(StrEnum):
    PROJECT_NOT_FOUND = "project_not_found"
    PROJECT_ACCESS_DENIED = "project_access_denied"
    TASK_NOT_FOUND = "task_not_found"
    MEMBER_NOT_FOUND = "member_not_found"
    PROJECT_MEMBER_NOT_FOUND = "project_member_not_found"
    ASSIGNEE_NOT_FOUND = "assignee_not_found"
    ASSIGNEE_NOT_MEMBER = "assignee_not_member"
    EDITOR_REQUIRED = "editor_required"
    OWNER_REQUIRED = "owner_required"
    OWNER_ROLE_IMMUTABLE = "owner_role_immutable"
    OWNER_CANNOT_BE_REMOVED = "owner_cannot_be_removed"
    TASK_CANNOT_PRECEDE_SELF = "task_cannot_precede_self"
    ANCHOR_TASK_NOT_FOUND = "anchor_task_not_found"
    CREATED_TASK_RELOAD_FAILED = "created_task_reload_failed"
    UPDATED_TASK_RELOAD_FAILED = "updated_task_reload_failed"
    MOVED_TASK_RELOAD_FAILED = "moved_task_reload_failed"


PROJECT_ERROR_MESSAGES: dict[ProjectErrorCode, str] = {
    ProjectErrorCode.PROJECT_NOT_FOUND: "Project not found",
    ProjectErrorCode.PROJECT_ACCESS_DENIED: "Project access denied",
    ProjectErrorCode.TASK_NOT_FOUND: "Task not found",
    ProjectErrorCode.MEMBER_NOT_FOUND: "Member not found",
    ProjectErrorCode.PROJECT_MEMBER_NOT_FOUND: "Project member not found",
    ProjectErrorCode.ASSIGNEE_NOT_FOUND: "Assignee not found",
    ProjectErrorCode.ASSIGNEE_NOT_MEMBER: "Assignee must be a project member",
    ProjectErrorCode.EDITOR_REQUIRED: "Project editor access required",
    ProjectErrorCode.OWNER_REQUIRED: "Project owner access required",
    ProjectErrorCode.OWNER_ROLE_IMMUTABLE: "The project owner role cannot be changed",
    ProjectErrorCode.OWNER_CANNOT_BE_REMOVED: "The project owner cannot be removed",
    ProjectErrorCode.TASK_CANNOT_PRECEDE_SELF: "A task cannot be moved before itself",
    ProjectErrorCode.ANCHOR_TASK_NOT_FOUND: "Anchor task not found in target column",
    ProjectErrorCode.CREATED_TASK_RELOAD_FAILED: "Failed to load created task",
    ProjectErrorCode.UPDATED_TASK_RELOAD_FAILED: "Failed to load updated task",
    ProjectErrorCode.MOVED_TASK_RELOAD_FAILED: "Failed to load moved task",
}


class ProjectError(Exception):
    def __init__(self, code: ProjectErrorCode) -> None:
        super().__init__(PROJECT_ERROR_MESSAGES[code])
        self.code = code
