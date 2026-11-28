from __future__ import annotations

import logging
from time import perf_counter

from backend.modules.ai.gateway import AiModelGateway
from backend.modules.rag import telemetry as metrics
from backend.modules.rag.concurrency import resource_budget
from backend.modules.rag.config import RagConfig
from backend.modules.rag.embedding_cache import embed_texts_with_cache
from backend.modules.rag.telemetry import traced

logger = logging.getLogger(__name__)


class LangChainEmbeddingAdapter:
    """Embedding adapter — uses existing AI provider registry, not hardcoded OpenAI."""

    def __init__(self, config: RagConfig | None = None):
        self.config = config or RagConfig.from_settings()
        self._gateway = AiModelGateway()

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        async with resource_budget("embedding"):
            return await self._gateway.embed_texts(
                texts,
                provider_key=self.config.embedding_provider,
                model=self.config.embedding_model,
            )


class EmbeddingService:
    def __init__(self, config: RagConfig | None = None):
        self.config = config or RagConfig.from_settings()
        self._adapter = LangChainEmbeddingAdapter(self.config)

    @traced("rag.embedding")
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        started = perf_counter()
        vectors = await embed_texts_with_cache(
            provider=self.config.embedding_provider,
            model=self.config.embedding_model,
            texts=texts,
            embed_fn=self._adapter.embed_texts,
            dimensions=getattr(self.config, "embedding_dimensions", None),
            model_version=getattr(self.config, "embedding_model_version", None),
            preprocessing_version=getattr(self.config, "embedding_preprocessing_version", None),
        )
        expected = getattr(self.config, "embedding_dimensions", None)
        invalid = (
            [index for index, vector in enumerate(vectors) if len(vector) != expected]
            if isinstance(expected, int)
            else []
        )
        if invalid and expected is not None:
            raise ValueError(
                "embedding provider returned vectors with unexpected dimension; "
                f"expected {expected}"
            )
        metrics.rag_embedding_latency_ms.observe((perf_counter() - started) * 1000)
        return vectors
