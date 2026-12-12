import asyncio
from unittest import TestCase
from unittest.mock import patch

from backend.api.router import build_api_router
from backend.core.config import settings
from backend.modules.capabilities import CAPABILITY_REGISTRY


def _paths(config) -> set[str]:
    router = build_api_router(config)
    return {route.path for route in router.routes}


class OptionalCapabilityRouteTests(TestCase):
    def test_minimal_router_keeps_identity_and_omits_optional_capabilities(self) -> None:
        config = settings.model_copy(
            update={
                "AI_ENABLED": False,
                "AI_MCP_ENABLED": False,
                "MEMORY_ENABLED": False,
                "RAG_ENABLED": False,
                "CALENDAR_ENABLED": False,
                "PROJECTS_ENABLED": False,
                "ORGANIZATIONS_ENABLED": False,
                "NOTIFICATIONS_ENABLED": False,
                "MESSAGING_ENABLED": False,
                "OBSERVABILITY_ENABLED": False,
                "SETTINGS_API_ENABLED": False,
                "ADMIN_API_ENABLED": False,
                "STT_ENABLED": False,
                "NOTES_ENABLED": False,
                "MEETINGS_ENABLED": False,
                "INTEGRATIONS_ENABLED": False,
            }
        )

        with patch("backend.api.capabilities.import_module", side_effect=AssertionError):
            paths = _paths(config)

        self.assertIn("/api/v1/capabilities", paths)
        paths.remove("/api/v1/capabilities")
        self.assertTrue(any(path.startswith("/api/v1/auth") for path in paths))
        self.assertTrue(any(path.startswith("/api/v1/users") for path in paths))
        self.assertTrue(any(path.startswith("/api/v1/profile") for path in paths))
        self.assertFalse(
            any(
                path.startswith(
                    (
                        "/api/v1/ai",
                        "/api/v1/agent",
                        "/api/v1/memory",
                        "/api/v1/rag",
                        "/api/v1/calendar",
                        "/api/v1/projects",
                        "/api/v1/organizations",
                        "/api/v1/notifications",
                        "/api/v1/messaging",
                        "/api/v1/observability",
                        "/api/v1/settings",
                        "/api/v1/admin",
                        "/api/v1/integrations",
                    )
                )
                for path in paths
            )
        )

    def test_agents_require_ai_and_agent_flag_independently(self) -> None:
        config = settings.model_copy(update={"AI_ENABLED": True, "AI_MCP_ENABLED": False})
        paths = _paths(config)

        self.assertTrue(any(path.startswith("/api/v1/ai") for path in paths))
        self.assertTrue(any(path.startswith("/api/v1/agent") for path in paths))

        config = settings.model_copy(update={"AI_ENABLED": True, "AI_AGENTS_ENABLED": False})
        self.assertFalse(any(path.startswith("/api/v1/agent") for path in _paths(config)))

        config = settings.model_copy(update={"AI_ENABLED": False, "AI_MCP_ENABLED": True})
        self.assertFalse(any(path.startswith("/api/v1/agent") for path in _paths(config)))

    def test_request_gate_uses_router_settings(self) -> None:
        config = settings.model_copy(update={"AI_ENABLED": True, "INTEGRATIONS_ENABLED": True})
        routes = build_api_router(config).routes
        for prefix, dependency_name, capability in (
            ("/api/v1/ai/", "require_ai_module", "ai"),
            ("/api/v1/integrations/", "require_integrations_module", "integrations"),
        ):
            route = next(route for route in routes if route.path.startswith(prefix))
            gate = next(
                dependency.call
                for dependency in route.dependant.dependencies
                if getattr(dependency.call, "__name__", "") == dependency_name
            )
            with patch.object(CAPABILITY_REGISTRY, "require_deployment_enabled") as require:
                asyncio.run(gate())
            require.assert_called_once_with(capability, config)
