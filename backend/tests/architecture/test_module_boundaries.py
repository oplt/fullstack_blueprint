from pathlib import Path

import pytest
from backend.scripts import check_architecture


@pytest.mark.parametrize(
    "source",
    [
        "from backend.modules.identity.repository import UsersRepository",
        "from backend.modules.identity import repository as users",
        "from ..identity.repository import UsersRepository",
        "import backend.modules.notifications.service as notifications",
        "if TYPE_CHECKING:\n    from backend.modules.identity.models import User",
        "from backend.modules.identity.public import IdentityRepository",
        "from backend.modules.identity.public import *",
        "import backend.modules.identity as identity",
        "from backend.modules import identity",
    ],
)
def test_projects_service_rejects_internal_cross_module_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    root = tmp_path / "backend"
    path = root / "modules" / "projects" / "service.py"
    path.parent.mkdir(parents=True)
    path.write_text(source)
    monkeypatch.setattr(check_architecture, "ROOT", tmp_path)
    monkeypatch.setattr(check_architecture, "BACKEND", root)

    violations = check_architecture.cross_module_boundary_violations(path)

    assert len(violations) == 1
    assert "internal cross-module import" in violations[0]


def test_projects_service_accepts_public_and_own_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "backend"
    path = root / "modules" / "projects" / "service.py"
    path.parent.mkdir(parents=True)
    path.write_text(
        "from backend.modules.identity.public import get_active_user\n"
        "from ..notifications.public import record_in_app_notification\n"
        "from .repository import ProjectsRepository\n"
        "from backend.core.cache import cache_key\n"
    )
    monkeypatch.setattr(check_architecture, "ROOT", tmp_path)
    monkeypatch.setattr(check_architecture, "BACKEND", root)

    assert check_architecture.cross_module_boundary_violations(path) == []


def test_new_project_file_has_no_implicit_cross_module_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "backend"
    path = root / "modules" / "projects" / "new_feature.py"
    path.parent.mkdir(parents=True)
    path.write_text("from backend.modules.identity.repository import UsersRepository")
    monkeypatch.setattr(check_architecture, "ROOT", tmp_path)
    monkeypatch.setattr(check_architecture, "BACKEND", root)

    assert check_architecture.cross_module_boundary_violations(path)


def test_project_repository_identity_join_is_documented_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "backend"
    path = root / "modules" / "projects" / "repository.py"
    path.parent.mkdir(parents=True)
    path.write_text("from backend.modules.identity.models import User")
    monkeypatch.setattr(check_architecture, "ROOT", tmp_path)
    monkeypatch.setattr(check_architecture, "BACKEND", root)

    assert check_architecture.cross_module_boundary_violations(path) == []


@pytest.mark.parametrize("name", ["service.py", "permissions.py", "errors.py"])
def test_project_application_rejects_transport_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    root = tmp_path / "backend"
    path = root / "modules" / "projects" / name
    path.parent.mkdir(parents=True)
    path.write_text("from fastapi import HTTPException")
    monkeypatch.setattr(check_architecture, "ROOT", tmp_path)
    monkeypatch.setattr(check_architecture, "BACKEND", root)

    assert check_architecture.dependency_boundary_violations(path) == [
        f"backend/modules/projects/{name}:1: application imports transport fastapi"
    ]


def test_project_router_may_import_http_adapter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "backend"
    path = root / "modules" / "projects" / "router.py"
    path.parent.mkdir(parents=True)
    path.write_text("from fastapi import HTTPException")
    monkeypatch.setattr(check_architecture, "ROOT", tmp_path)
    monkeypatch.setattr(check_architecture, "BACKEND", root)

    assert check_architecture.dependency_boundary_violations(path) == []
