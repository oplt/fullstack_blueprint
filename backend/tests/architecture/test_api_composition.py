from backend.api.router import build_api_router
from backend.core.db.base import Base
from backend.modules.admin import models as admin_models  # noqa: F401
from backend.modules.admin.dependencies import get_admin_user
from backend.modules.integrations import models as integration_models  # noqa: F401


def test_application_routes_are_registered() -> None:
    paths = {route.path for route in build_api_router().routes}
    for path in (
        "/api/v1/projects",
        "/api/v1/ai/documents",
        "/api/v1/rag/documents",
        "/api/v1/calendar/items",
        "/api/v1/memory",
        "/api/v1/mcp/connections",
        "/api/v1/admin/users",
        "/api/v1/settings/config",
    ):
        assert path in paths
    assert "/api/v1/capabilities" not in paths


def test_moved_models_keep_existing_tables() -> None:
    for table in (
        "storage_objects",
        "integration_definitions",
        "tenant_integrations",
        "integration_audit_events",
        "analytics_events",
        "data_lifecycle_jobs",
    ):
        assert table in Base.metadata.tables


def test_admin_routes_keep_their_role_check() -> None:
    routes = {route.path: route for route in build_api_router().routes}
    for path in ("/api/v1/admin/users", "/api/v1/settings/config"):
        assert any(
            dependency.call is get_admin_user for dependency in routes[path].dependant.dependencies
        )
