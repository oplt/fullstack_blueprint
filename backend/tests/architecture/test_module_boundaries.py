from graphlib import CycleError
from pathlib import Path

import pytest
from backend.modules.capabilities import CapabilityDefinition, CapabilityRegistry
from backend.scripts import check_architecture


def test_public_interface_cannot_export_imported_repository(tmp_path, monkeypatch):
    monkeypatch.setattr(check_architecture, "ROOT", tmp_path)
    path = tmp_path / "public.py"
    path.write_text("from .repository import Repo as Service\n__all__ = ['Service']")
    assert check_architecture.public_export_violations(path)
    path.write_text("def lookup(): pass\n__all__ = ['lookup']")
    assert not check_architecture.public_export_violations(path)


def test_registry_rejects_reciprocal_dependencies() -> None:
    with pytest.raises(CycleError):
        CapabilityRegistry(
            (
                CapabilityDefinition("a", "A", "", dependencies=("b",)),
                CapabilityDefinition("b", "B", "", dependencies=("a",)),
            )
        )


def test_route_refresh_is_session_specific(tmp_path, monkeypatch):
    monkeypatch.setattr(check_architecture, "ROOT", tmp_path)
    path = tmp_path / "router.py"
    path.write_text(
        "async def handle(connection: AsyncSession, widget):\n"
        "    scoped = connection\n"
        "    await scoped.refresh(widget)\n"
        "    widget.refresh()\n"
    )
    assert check_architecture.check_file(path) == ["router.py:3: direct session operation"]


def test_new_module_cannot_import_nested_foreign_implementation(tmp_path, monkeypatch):
    root = tmp_path / "backend"
    path = root / "modules" / "new_module" / "nested" / "service.py"
    path.parent.mkdir(parents=True)
    path.write_text("if TYPE_CHECKING:\n    from ...ai.providers import private as adapter")
    monkeypatch.setattr(check_architecture, "ROOT", tmp_path)
    monkeypatch.setattr(check_architecture, "BACKEND", root)
    assert len(check_architecture.cross_module_boundary_violations(path)) == 1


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
