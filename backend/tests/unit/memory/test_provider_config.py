"""Configuration must match provider credentials, destinations and model contracts."""

from dataclasses import replace
from pathlib import Path

import pytest
from backend.core.config import settings
from backend.modules.memory.config import MemoryConfig, validate_memory_config
from backend.modules.memory.provider_config import oss_mem0_config, validate_endpoint


@pytest.mark.parametrize(
    "provider,expected",
    [
        ("openai", "openai-key"),
        ("openai_compatible", "compatible-key"),
    ],
)
def test_oss_credentials_follow_selected_provider(monkeypatch, provider, expected):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "openai-key")
    monkeypatch.setattr(settings, "AI_COMPATIBLE_API_KEY", "compatible-key")
    config = replace(
        MemoryConfig.from_settings(),
        mem0_oss_llm_provider=provider,
        mem0_oss_llm_model="chosen-model",
        mem0_oss_llm_api_key="",
    )
    assert oss_mem0_config(config)["llm"]["config"]["api_key"] == expected
    config = replace(config, mem0_oss_llm_api_key="independent-key")
    assert oss_mem0_config(config)["llm"]["config"]["api_key"] == "independent-key"


@pytest.mark.parametrize(
    "url",
    [
        "https://untrusted.invalid/v1",
        "https://user:pass@api.mem0.ai",
        "https://api.mem0.ai/?token=secret",
        "file:///tmp/x",
        "https://api.mem0.ai:invalid",
    ],
)
def test_endpoint_validation_rejects_untrusted_or_credential_bearing_urls(url):
    with pytest.raises(RuntimeError):
        validate_endpoint(url, MemoryConfig.from_settings())


def test_custom_host_must_be_explicitly_allowed():
    config = replace(MemoryConfig.from_settings(), mem0_allowed_hosts="memory.example.test")
    validate_endpoint("https://memory.example.test", config)
    validate_endpoint("http://127.0.0.1:11434", config)


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_invalid_timeout_is_rejected_at_startup(timeout):
    config = replace(
        MemoryConfig.from_settings(),
        enabled=True,
        mem0_mode="hosted",
        mem0_api_key="key",
        mem0_base_url="",
        provider_timeout_seconds=timeout,
    )
    with pytest.raises(RuntimeError, match="timeouts"):
        validate_memory_config(config)


def test_compose_propagates_memory_provider_to_api_and_worker():
    root = Path(__file__).resolve().parents[4]
    compose = (root / "infra/docker-compose.yml").read_text()
    env_example = (root / "infra/.env.example").read_text()

    assert "x-memory-environment: &memory-environment" in compose
    assert "<<: [*messaging-environment, *memory-environment]" in compose
    assert "MEMORY_PROVIDER: ${MEMORY_PROVIDER:-}" in compose
    assert "RAG_EMBEDDING_MODEL: ${RAG_EMBEDDING_MODEL:-text-embedding-3-small}" in compose
    assert "MEMORY_PROVIDER=" in env_example
    assert "RAG_EMBEDDING_MODEL=" in env_example


def test_compatible_models_map_to_the_locked_sdk_provider(monkeypatch):
    monkeypatch.setattr(settings, "AI_COMPATIBLE_API_KEY", "compatible-key")
    config = replace(
        MemoryConfig.from_settings(),
        mem0_oss_llm_provider="openai_compatible",
        mem0_oss_llm_model="chosen-chat",
        mem0_oss_embedder_provider="openai_compatible",
        mem0_oss_embedder_model="chosen-embedding",
    )
    resolved = oss_mem0_config(config)
    sdk = pytest.importorskip("mem0.configs.base")
    sdk.MemoryConfig(**resolved)


@pytest.mark.parametrize("field", ["mem0_oss_llm_base_url", "mem0_oss_embedder_base_url"])
def test_memory_endpoint_overrides_obey_local_only_policy(monkeypatch, field):
    from backend.core.processing_policy import PolicyViolation, ProcessingPolicy, use_policy  # noqa: PLC0415 - targeted policy regression
    from backend.tests.unit.memory.test_service_flow import _service  # noqa: PLC0415 - service fixture

    config = replace(
        MemoryConfig.from_settings(),
        enabled=True,
        mem0_mode="oss",
        mem0_oss_llm_base_url="http://127.0.0.1:11434",
        mem0_oss_embedder_base_url="http://127.0.0.1:11434",
    )
    config = replace(config, **{field: "https://remote.example.test/v1"})
    service, _ = _service(monkeypatch, payload={}, config=config)
    with use_policy(ProcessingPolicy.LOCAL_ONLY), pytest.raises(PolicyViolation):
        service._enforce_memory_policy()


@pytest.mark.parametrize("value", ['{"embedding_model_dims": 17}', '{"port": NaN}'])
def test_invalid_vector_configuration_is_not_silently_overridden(value):
    config = replace(
        MemoryConfig.from_settings(),
        mem0_oss_vector_store_config_json=value,
        mem0_oss_embedding_dimensions=3,
    )
    with pytest.raises(RuntimeError):
        oss_mem0_config(config)


def test_remote_vector_store_obeys_local_only_policy(monkeypatch):
    from backend.core.processing_policy import PolicyViolation, ProcessingPolicy, use_policy  # noqa: PLC0415 - targeted policy regression
    from backend.tests.unit.memory.test_service_flow import _service  # noqa: PLC0415 - service fixture

    config = replace(
        MemoryConfig.from_settings(),
        enabled=True,
        mem0_mode="oss",
        mem0_oss_llm_base_url="http://127.0.0.1:11434",
        mem0_oss_embedder_base_url="http://127.0.0.1:11434",
        mem0_oss_vector_store_config_json=('{"url": "https://remote.test", "api_key": "key"}'),
    )
    service, _ = _service(monkeypatch, payload={}, config=config)
    with use_policy(ProcessingPolicy.LOCAL_ONLY), pytest.raises(PolicyViolation):
        service._enforce_memory_policy()
