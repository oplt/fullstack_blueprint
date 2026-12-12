from fastapi import APIRouter, Depends

from backend.api.capabilities import include_registered_router
from backend.api.capabilities import router as capabilities_router
from backend.core.config import Settings, settings
from backend.modules.capabilities import CAPABILITY_REGISTRY
from backend.modules.identity.auth_routes import router as auth_router
from backend.modules.identity.router import profile_router, users_router


def build_api_router(capability_settings: Settings = settings) -> APIRouter:
    async def require_ai_module() -> None:
        CAPABILITY_REGISTRY.require_deployment_enabled("ai", capability_settings)

    async def require_integrations_module() -> None:
        CAPABILITY_REGISTRY.require_deployment_enabled("integrations", capability_settings)

    router = APIRouter(prefix="/api/v1")
    router.include_router(auth_router, prefix="/auth", tags=["auth"])
    router.include_router(capabilities_router, prefix="/capabilities", tags=["capabilities"])
    include_registered_router(
        router,
        "ai",
        capability_settings=capability_settings,
        prefix="/ai",
        tag="ai",
        dependencies=[Depends(require_ai_module)],
    )
    include_registered_router(
        router,
        "agents",
        capability_settings=capability_settings,
        prefix="/agent",
        tag="agent",
        dependencies=[Depends(require_ai_module)],
    )
    for identifier, prefix, tag in (
        ("mcp", "/mcp", "mcp"),
        ("memory", "/memory", "memory"),
        ("rag", "/rag", "rag"),
        ("speech", "/speech", "speech"),
        ("notes", "/notes", "notes"),
        ("meetings", "/meetings", "meetings"),
        ("calendar", "/calendar", "calendar"),
        ("organizations", "/organizations", "organizations"),
        ("projects", "/projects", "projects"),
        ("notifications", "/notifications", "notifications"),
        ("messaging", "/messaging", "messaging"),
        ("observability", "/observability", "observability"),
        ("settings_api", "/settings", "settings"),
        ("admin_api", "/admin", "admin"),
    ):
        include_registered_router(
            router,
            identifier,
            capability_settings=capability_settings,
            prefix=prefix,
            tag=tag,
        )
    router.include_router(users_router, prefix="/users", tags=["users"])
    router.include_router(profile_router, prefix="/profile", tags=["profile"])
    include_registered_router(
        router,
        "integrations",
        capability_settings=capability_settings,
        prefix="/integrations",
        tag="integrations",
        dependencies=[Depends(require_integrations_module)],
    )
    return router


api_router = build_api_router()
