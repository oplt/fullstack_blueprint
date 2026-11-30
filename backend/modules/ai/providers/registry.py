"""Configured provider selection and embedding entry points."""

from __future__ import annotations

from datetime import UTC, datetime
from time import monotonic, perf_counter
from typing import Any

from backend.core.config import settings
from backend.core.processing_policy import (
    allows_cloud_text,
    current_policy,
    provider_is_remote,
)
from backend.modules.ai.contracts import AiCapability
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.ai.providers.anthropic import AnthropicProvider
from backend.modules.ai.providers.common import BaseAiProvider
from backend.modules.ai.providers.local import LocalHeuristicProvider
from backend.modules.ai.providers.openai import OpenAICompatibleProvider, OpenAIProvider
from backend.modules.ai.routing import ModelRegistry

_DISCOVERY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


class AiProviderRegistry:
    def __init__(self):
        providers: list[BaseAiProvider] = [
            LocalHeuristicProvider(),
            OpenAIProvider(),
            AnthropicProvider(),
        ]
        if settings.AI_COMPATIBLE_BASE_URL:
            providers.append(OpenAICompatibleProvider())
        self._providers = {provider.key: provider for provider in providers}

    def get(self, key: str | None) -> BaseAiProvider:
        provider_key = (key or settings.AI_DEFAULT_PROVIDER).strip().lower()
        provider = self._providers.get(provider_key)
        if not provider:
            raise AiProviderError(
                f"Unknown AI provider: {provider_key}",
                kind=AiErrorKind.INVALID_REQUEST,
                provider_key=provider_key,
            )
        return provider

    def descriptors(self) -> list[dict[str, Any]]:
        specs = ModelRegistry().all()
        descriptors: list[dict[str, Any]] = []
        for provider in sorted(self._providers.values(), key=lambda item: item.key):
            provider_specs = [spec for spec in specs if spec.provider_key == provider.key]
            generation = next(
                (spec for spec in provider_specs if AiCapability.TEXT in spec.capabilities),
                None,
            )
            descriptors.append(
                {
                    "key": provider.key,
                    "label": provider.key.replace("_", " ").title(),
                    "supports_generation": AiCapability.TEXT in provider.capabilities,
                    "supports_embeddings": AiCapability.EMBEDDINGS in provider.capabilities,
                    "capabilities": sorted(
                        capability.value for capability in provider.capabilities
                    ),
                    "default_model": generation.model_id if generation else None,
                    "available": bool(provider_specs),
                }
            )
        return descriptors

    def embedding_provider_and_model(
        self,
        *,
        model: str | None = None,
        module_model: str | None = None,
    ) -> tuple[BaseAiProvider, str]:
        provider = self.get(settings.AI_EMBEDDING_PROVIDER)
        selected = (model or module_model or getattr(provider, "embedding_model", "")).strip()
        if not selected:
            raise AiProviderError(
                f"No embedding model is configured for provider {provider.key}",
                kind=AiErrorKind.CONFIGURATION,
                provider_key=provider.key,
            )
        return provider, selected

    async def test_connection(self, provider_key: str) -> dict[str, Any]:
        provider = self.get(provider_key)
        cache_key = f"{provider.key}:{getattr(provider, 'base_url', '')}"
        cached = _DISCOVERY_CACHE.get(cache_key)
        now = monotonic()
        if cached is not None and now - cached[0] < settings.AI_DISCOVERY_CACHE_SECONDS:
            return cached[1]
        started = perf_counter()
        specs = ModelRegistry().all()
        provider_specs = [spec for spec in specs if spec.provider_key == provider.key]
        generation = next(
            (spec for spec in provider_specs if AiCapability.TEXT in spec.capabilities), None
        )
        embedding = next(
            (spec for spec in provider_specs if AiCapability.EMBEDDINGS in spec.capabilities),
            None,
        )
        base_url = getattr(provider, "base_url", None)
        result: dict[str, Any] = {
            "provider_key": provider.key,
            "endpoint": base_url,
            "reachable": False,
            "models": [],
            "configured_model_installed": False,
            "embedding_model_installed": False,
            "embedding_dimensions": None,
            "api_mode": getattr(provider, "api_mode", None),
            "latency_ms": None,
            "verified_at": datetime.now(UTC),
            "error": None,
        }
        if provider_is_remote(provider.key, base_url=base_url) and not allows_cloud_text(
            current_policy()
        ):
            result["error"] = "remote discovery is blocked by processing policy"
            return result
        try:
            models = await provider.discover_models()
            result["reachable"] = True
            result["models"] = models
            result["configured_model_installed"] = bool(
                generation and generation.model_id in models
            )
            if embedding and embedding.model_id in models:
                result["embedding_model_installed"] = True
                vectors = await provider.embed_texts(["dimension probe"], model=embedding.model_id)
                if vectors:
                    result["embedding_dimensions"] = len(vectors[0])
        except Exception as exc:
            result["error"] = type(exc).__name__
        result["latency_ms"] = int((perf_counter() - started) * 1000)
        _DISCOVERY_CACHE[cache_key] = (now, result)
        return result

    async def embed_texts(
        self, texts: list[str], *, model: str | None = None, module_model: str | None = None
    ) -> list[list[float]]:
        provider, selected = self.embedding_provider_and_model(
            model=model, module_model=module_model
        )
        return await provider.embed_texts(texts, model=selected)
