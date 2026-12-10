"""Canonical application boundary for model execution.

Business modules use this gateway for generation, streaming, and embeddings.
Provider adapters remain responsible for translating the application contract
to each provider's SDK or HTTP API.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import aclosing

from backend.core.config import settings
from backend.core.processing_policy import (
    current_policy,
    ensure_embeddings_allowed,
    ensure_text_allowed,
)
from backend.modules.ai.contracts import (
    AiCapability,
    AiProviderRequest,
    AiProviderResponse,
    AiStreamEvent,
    AiTaskType,
)
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.ai.providers import AiProviderRegistry, BaseAiProvider
from backend.modules.ai.routing import ModelRegistry, ModelSpec, RoutingPolicy
from backend.modules.ai.schemas import AiProviderDescriptor
from backend.modules.ai.streaming import AiStreamingService


class AiModelGateway:
    """Select models and execute typed operations through provider adapters."""

    def __init__(
        self,
        *,
        providers: AiProviderRegistry | None = None,
        models: ModelRegistry | None = None,
    ) -> None:
        self.providers = providers or AiProviderRegistry()
        self.models = models or ModelRegistry()

    @staticmethod
    def list_provider_descriptors() -> list[AiProviderDescriptor]:
        return [
            AiProviderDescriptor(**descriptor) for descriptor in AiProviderRegistry().descriptors()
        ]

    def select(
        self,
        task: AiTaskType,
        *,
        policy: RoutingPolicy | None = None,
        provider_key: str | None = None,
        model: str | None = None,
    ) -> tuple[BaseAiProvider, ModelSpec | None, str]:
        if provider_key or model:
            provider = self.providers.get(provider_key)
            try:
                spec = self.models.route(
                    task,
                    policy=policy,
                    requested_provider=provider.key,
                    requested_model=model,
                )
            except AiProviderError:
                if not (
                    settings.AI_ALLOW_UNREGISTERED_MODELS and not settings.is_production and model
                ):
                    raise
                return provider, None, model
            return provider, spec, spec.model_id

        spec = self.models.route(
            task,
            policy=policy,
            requested_provider=settings.AI_DEFAULT_PROVIDER,
        )
        return self.providers.get(spec.provider_key), spec, spec.model_id

    async def generate(
        self,
        request: AiProviderRequest,
        *,
        policy: RoutingPolicy | None = None,
    ) -> AiProviderResponse:
        task = self._task_type(request)
        provider, spec, model = self.select(
            task,
            policy=policy,
            provider_key=request.metadata.get("provider_key"),
            model=request.model,
        )
        ensure_text_allowed(
            current_policy(),
            provider_key=provider.key,
            base_url=getattr(provider, "base_url", None),
        )
        self._check_cancellation(request)
        normalized = request.model_copy(update={"model": model})
        response = await provider.generate_contract(normalized)
        return self._add_cost(response, spec)

    async def generate_contract(self, request: AiProviderRequest) -> AiProviderResponse:
        """Compatibility method for the agent provider-port contract."""

        return await self.generate(request)

    def stream(
        self,
        request: AiProviderRequest,
        *,
        policy: RoutingPolicy | None = None,
    ) -> AsyncIterator[AiStreamEvent]:
        async def _stream() -> AsyncIterator[AiStreamEvent]:
            provider, _spec, model = self.select(
                self._task_type(request),
                policy=policy,
                provider_key=request.metadata.get("provider_key"),
                model=request.model,
            )
            ensure_text_allowed(
                current_policy(),
                provider_key=provider.key,
                base_url=getattr(provider, "base_url", None),
            )
            self._check_cancellation(request)
            normalized = request.model_copy(update={"model": model})
            async with aclosing(AiStreamingService().stream(provider, normalized)) as upstream:  # pyright: ignore[reportArgumentType]
                async for event in upstream:
                    self._check_cancellation(request)
                    yield event

        return _stream()

    async def embed_texts(
        self,
        texts: list[str],
        *,
        provider_key: str,
        model: str | None = None,
    ) -> list[list[float]]:
        provider = self.providers.get(provider_key)
        ensure_embeddings_allowed(
            current_policy(),
            provider_key=provider.key,
            base_url=getattr(provider, "base_url", None),
        )
        try:
            spec = self.models.route(
                AiTaskType.EMBEDDING,
                requested_provider=provider.key,
                requested_model=model,
            )
        except AiProviderError:
            if not (settings.AI_ALLOW_UNREGISTERED_MODELS and not settings.is_production and model):
                raise
            selected_model = model
            expected_dimensions = None
        else:
            selected_model = spec.model_id
            expected_dimensions = (
                settings.RAG_EMBEDDING_DIMENSIONS
                if provider.key == settings.RAG_EMBEDDING_PROVIDER
                and selected_model == settings.RAG_EMBEDDING_MODEL
                else None
            )
        vectors = await provider.embed_texts(texts, model=selected_model)
        if len(vectors) != len(texts):
            raise AiProviderError(
                "Embedding provider returned an unexpected item count",
                kind=AiErrorKind.PROVIDER,
                provider_key=provider.key,
            )
        if expected_dimensions is not None and any(
            len(vector) != expected_dimensions for vector in vectors
        ):
            raise AiProviderError(
                "Embedding provider returned an unexpected vector dimension",
                kind=AiErrorKind.PROVIDER,
                provider_key=provider.key,
            )
        return vectors

    @staticmethod
    def _task_type(request: AiProviderRequest) -> AiTaskType:
        if request.tools:
            return AiTaskType.TOOL_USE
        if request.response_format == "json":
            return AiTaskType.STRUCTURED
        return AiTaskType.GENERATION

    @staticmethod
    def _require_capability(spec: ModelSpec, task: AiTaskType) -> None:
        required = {
            AiTaskType.EMBEDDING: AiCapability.EMBEDDINGS,
            AiTaskType.STRUCTURED: AiCapability.STRUCTURED_OUTPUT,
            AiTaskType.TOOL_USE: AiCapability.TOOL_CALLING,
            AiTaskType.MULTIMODAL: AiCapability.MULTIMODAL,
            AiTaskType.REASONING: AiCapability.REASONING,
        }.get(task, AiCapability.TEXT)
        if required not in spec.capabilities:
            raise AiProviderError(
                "Requested model does not support this operation",
                kind=AiErrorKind.INVALID_REQUEST,
                provider_key=spec.provider_key,
            )

    @staticmethod
    def _check_cancellation(request: AiProviderRequest) -> None:
        event = request.cancellation_event
        if event is not None and event.is_set():
            raise AiProviderError(
                "AI request cancelled",
                kind=AiErrorKind.CANCELLED,
                provider_key=request.metadata.get("provider_key", "unknown"),
            )

    @staticmethod
    def _add_cost(
        response: AiProviderResponse,
        spec: ModelSpec | None,
    ) -> AiProviderResponse:
        if spec is None:
            return response
        cost_micros = round(
            (
                response.usage.input_tokens * spec.input_cost_per_million
                + response.usage.output_tokens * spec.output_cost_per_million
            )
            / 1_000_000
        )
        return response.model_copy(
            update={"raw_metadata": {**response.raw_metadata, "cost_micros": cost_micros}}
        )


__all__ = ["AiModelGateway"]
