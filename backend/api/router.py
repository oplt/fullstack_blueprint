from fastapi import APIRouter

from backend.api.observability import router as observability_router
from backend.modules.admin.router import router as admin_router
from backend.modules.admin.settings.router import router as settings_router
from backend.modules.agents.router import router as agents_router
from backend.modules.ai.router import router as ai_router
from backend.modules.calendar.router import router as calendar_router
from backend.modules.identity.auth_routes import router as auth_router
from backend.modules.identity.organizations.router import router as organizations_router
from backend.modules.identity.router import profile_router, users_router
from backend.modules.integrations.router import router as integrations_router
from backend.modules.mcp.router import router as mcp_router
from backend.modules.meetings.router import router as meetings_router
from backend.modules.memory.router import router as memory_router
from backend.modules.messaging.router import router as messaging_router
from backend.modules.notes.router import router as notes_router
from backend.modules.notifications.router import router as notifications_router
from backend.modules.projects.router import router as projects_router
from backend.modules.rag.router import router as rag_router
from backend.modules.speech.router import router as speech_router


def build_api_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    router.include_router(auth_router, prefix="/auth", tags=["auth"])
    router.include_router(users_router, prefix="/users", tags=["users"])
    router.include_router(profile_router, prefix="/profile", tags=["profile"])
    for module_router, prefix, tag in (
        (ai_router, "/ai", "ai"),
        (agents_router, "/agent", "agent"),
        (mcp_router, "/mcp", "mcp"),
        (memory_router, "/memory", "memory"),
        (rag_router, "/rag", "rag"),
        (speech_router, "/speech", "speech"),
        (notes_router, "/notes", "notes"),
        (meetings_router, "/meetings", "meetings"),
        (calendar_router, "/calendar", "calendar"),
        (organizations_router, "/organizations", "organizations"),
        (projects_router, "/projects", "projects"),
        (notifications_router, "/notifications", "notifications"),
        (messaging_router, "/messaging", "messaging"),
        (observability_router, "/observability", "observability"),
        (settings_router, "/settings", "settings"),
        (admin_router, "/admin", "admin"),
        (integrations_router, "/integrations", "integrations"),
    ):
        router.include_router(module_router, prefix=prefix, tags=[tag])
    return router


api_router = build_api_router()
