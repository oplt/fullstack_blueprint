import pytest
from backend.api.main import app as production_app
from backend.api.project_errors import PROJECT_HTTP_STATUS, register_project_exception_handler
from backend.modules.projects.errors import ProjectError, ProjectErrorCode
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    ("code", "status", "detail"),
    [
        (ProjectErrorCode.PROJECT_NOT_FOUND, 404, "Project not found"),
        (ProjectErrorCode.PROJECT_ACCESS_DENIED, 403, "Project access denied"),
        (ProjectErrorCode.TASK_NOT_FOUND, 404, "Task not found"),
        (ProjectErrorCode.EDITOR_REQUIRED, 403, "Project editor access required"),
        (ProjectErrorCode.OWNER_ROLE_IMMUTABLE, 400, "The project owner role cannot be changed"),
        (ProjectErrorCode.ASSIGNEE_NOT_MEMBER, 422, "Assignee must be a project member"),
        (ProjectErrorCode.CREATED_TASK_RELOAD_FAILED, 500, "Failed to load created task"),
    ],
)
def test_project_application_errors_keep_http_contract(
    code: ProjectErrorCode, status: int, detail: str
) -> None:
    app = FastAPI()
    register_project_exception_handler(app)

    @app.get("/test")
    def fail() -> None:
        raise ProjectError(code)

    response = TestClient(app).get("/test")

    assert response.status_code == status
    assert response.json()["detail"] == detail
    assert response.json()["title"] == "HTTP error"
    assert response.headers["content-type"] == "application/problem+json"


def test_all_project_errors_have_http_mapping() -> None:
    assert set(PROJECT_HTTP_STATUS) == set(ProjectErrorCode)
    assert ProjectError in production_app.exception_handlers
