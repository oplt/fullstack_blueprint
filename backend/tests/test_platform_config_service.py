import pytest

from backend.core.config import settings
from backend.modules.capabilities import CAPABILITY_REGISTRY
from backend.modules.platform import PlatformConfigService


@pytest.fixture(autouse=True)
def _deployment_prerequisites(monkeypatch: pytest.MonkeyPatch) -> None:
    # Module-pack resolution depends on deployment prerequisites that may be
    # disabled by the ambient environment. Pin them so the tests are stable.
    monkeypatch.setattr(settings, "AI_ENABLED", False)
    monkeypatch.setattr(settings, "PLATFORM_API_ENABLED", True)


def test_module_pack_resolves_its_catalog_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    assert PlatformConfigService._resolve_enabled_modules("lean_saas", {}) == [
        "ai",
        "billing",
        "api_keys",
        "feature_flags",
    ]


def test_explicit_module_overrides_take_precedence_over_pack(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    assert PlatformConfigService._resolve_enabled_modules(
        "lean_saas", {"billing": False, "webhooks": True}
    ) == ["ai", "api_keys", "webhooks", "feature_flags"]


def test_module_pack_excludes_deployment_disabled_modules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "AI_ENABLED", False)
    assert PlatformConfigService._resolve_enabled_modules("lean_saas", {}) == [
        "billing",
        "api_keys",
        "feature_flags",
    ]


def test_speech_capability_requires_ai_and_stt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    # Local faster-whisper works without a cloud provider key.
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    assert CAPABILITY_REGISTRY.deployment_enabled("speech", settings)

    monkeypatch.setattr(settings, "STT_ENABLED", False)
    assert not CAPABILITY_REGISTRY.deployment_enabled("speech", settings)

    # Speech is canonical and independent of the AI module.
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    monkeypatch.setattr(settings, "AI_ENABLED", False)
    assert CAPABILITY_REGISTRY.deployment_enabled("speech", settings)
