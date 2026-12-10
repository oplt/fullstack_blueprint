from importlib import import_module

from fastapi import APIRouter

from backend.core.config import Settings, settings
from backend.modules.capabilities import CAPABILITY_REGISTRY

router = APIRouter()


@router.get("")
async def list_available_capabilities():
    speech_enabled = CAPABILITY_REGISTRY.deployment_enabled("speech", settings)
    return {
        "available_features": [
            item.identifier
            for item in CAPABILITY_REGISTRY.all()
            if CAPABILITY_REGISTRY.deployment_enabled(item.identifier, settings)
        ],
        "speech": {
            "enabled": speech_enabled,
            "max_duration_seconds": settings.STT_MAX_DURATION_SECONDS,
            "max_audio_bytes": settings.STT_MAX_AUDIO_BYTES,
        },
    }


def include_registered_router(
    target: APIRouter,
    identifier: str,
    *,
    capability_settings: Settings,
    prefix: str,
    tag: str,
    dependencies: list | None = None,
) -> None:
    definition = CAPABILITY_REGISTRY.get(identifier)
    if not definition.router or not CAPABILITY_REGISTRY.deployment_enabled(
        identifier, capability_settings
    ):
        return
    module_path, attribute = definition.router.split(":", maxsplit=1)
    # Registry-controlled module path (not request input); the capability registry
    # is the allowlist that decides which modules may be imported.
    # nosemgrep: python.lang.security.audit.non-literal-import.non-literal-import
    router = getattr(import_module(module_path), attribute)
    target.include_router(router, prefix=prefix, tags=[tag], dependencies=dependencies or [])
