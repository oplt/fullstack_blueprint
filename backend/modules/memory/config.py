from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

from backend.core.config import settings


@dataclass(frozen=True, slots=True)
class MemoryConfig:
    enabled: bool
    write_enabled: bool
    audit_enabled: bool
    default_limit: int
    min_confidence: float
    session_ttl_days: int
    default_retention_days: int
    consent_required: bool
    sensitive_filter_enabled: bool
    mem0_mode: str
    mem0_api_key: str = field(repr=False)
    mem0_org_id: str
    mem0_project_id: str
    mem0_base_url: str
    mem0_oss_llm_provider: str
    mem0_oss_llm_model: str
    mem0_oss_embedder_provider: str
    mem0_oss_embedder_model: str
    mem0_oss_vector_store_provider: str
    mem0_oss_vector_store_config_json: str
    mem0_oss_collection_name: str
    mem0_oss_embedding_dimensions: int
    app_id: str
    extraction_enabled: bool
    extraction_model: str
    extraction_timeout_seconds: float
    extraction_max_attempts: int
    extraction_fallback_enabled: bool
    hybrid_search_enabled: bool
    entity_extraction_enabled: bool
    consolidation_enabled: bool
    consolidation_candidate_limit: int
    top_k: int
    context_token_budget: int
    dedup_threshold: float
    max_concurrency: int
    provider_timeout_seconds: float = 10.0
    provider_init_timeout_seconds: float = 30.0
    mem0_allowed_hosts: str = ""
    mem0_oss_llm_api_key: str = field(default="", repr=False)
    mem0_oss_llm_base_url: str = ""
    mem0_oss_embedder_api_key: str = field(default="", repr=False)
    mem0_oss_embedder_base_url: str = ""
    provider: str = ""

    @classmethod
    def from_settings(cls) -> MemoryConfig:
        return cls(
            enabled=settings.MEMORY_ENABLED,
            write_enabled=settings.MEMORY_WRITE_ENABLED,
            audit_enabled=settings.MEMORY_AUDIT_ENABLED,
            default_limit=settings.MEMORY_DEFAULT_LIMIT,
            min_confidence=settings.MEMORY_MIN_CONFIDENCE,
            session_ttl_days=settings.MEMORY_SESSION_TTL_DAYS,
            default_retention_days=settings.MEMORY_DEFAULT_RETENTION_DAYS,
            consent_required=settings.MEMORY_CONSENT_REQUIRED,
            sensitive_filter_enabled=settings.MEMORY_SENSITIVE_FILTER_ENABLED,
            mem0_mode=(
                "oss"
                if settings.MEMORY_PROVIDER == "mem0_oss"
                else ("self_hosted" if settings.MEM0_BASE_URL else "hosted")
                if settings.MEMORY_PROVIDER == "mem0_hosted"
                else settings.MEM0_MODE
            ),
            mem0_api_key=settings.MEM0_API_KEY,
            mem0_org_id=settings.MEM0_ORG_ID,
            mem0_project_id=settings.MEM0_PROJECT_ID,
            mem0_base_url=settings.MEM0_BASE_URL,
            mem0_oss_llm_provider=settings.MEM0_OSS_LLM_PROVIDER,
            mem0_oss_llm_model=settings.MEM0_OSS_LLM_MODEL,
            mem0_oss_embedder_provider=settings.MEM0_OSS_EMBEDDER_PROVIDER,
            mem0_oss_embedder_model=settings.MEM0_OSS_EMBEDDER_MODEL,
            mem0_oss_vector_store_provider=settings.MEM0_OSS_VECTOR_STORE_PROVIDER,
            mem0_oss_vector_store_config_json=settings.MEM0_OSS_VECTOR_STORE_CONFIG_JSON,
            mem0_oss_collection_name=settings.MEM0_OSS_COLLECTION_NAME,
            mem0_oss_embedding_dimensions=settings.MEM0_OSS_EMBEDDING_DIMENSIONS
            or settings.RAG_EMBEDDING_DIMENSIONS,
            app_id=settings.APP_NAME,
            extraction_enabled=settings.MEMORY_EXTRACTION_ENABLED,
            extraction_model=settings.MEMORY_EXTRACTION_MODEL,
            extraction_timeout_seconds=settings.MEMORY_EXTRACTION_TIMEOUT_SECONDS,
            extraction_max_attempts=settings.MEMORY_EXTRACTION_MAX_ATTEMPTS,
            extraction_fallback_enabled=settings.MEMORY_EXTRACTION_FALLBACK_ENABLED,
            hybrid_search_enabled=settings.MEMORY_HYBRID_SEARCH_ENABLED,
            entity_extraction_enabled=settings.MEMORY_ENTITY_EXTRACTION_ENABLED,
            consolidation_enabled=settings.MEMORY_CONSOLIDATION_ENABLED,
            consolidation_candidate_limit=settings.MEMORY_CONSOLIDATION_CANDIDATE_LIMIT,
            top_k=settings.MEMORY_TOP_K,
            context_token_budget=settings.MEMORY_CONTEXT_TOKEN_BUDGET,
            dedup_threshold=settings.MEMORY_DEDUP_THRESHOLD,
            max_concurrency=settings.MEMORY_MAX_CONCURRENCY,
            provider_timeout_seconds=settings.MEMORY_PROVIDER_TIMEOUT_SECONDS,
            provider_init_timeout_seconds=settings.MEMORY_PROVIDER_INIT_TIMEOUT_SECONDS,
            mem0_allowed_hosts=settings.MEM0_ALLOWED_HOSTS,
            mem0_oss_llm_api_key=settings.MEM0_OSS_LLM_API_KEY,
            mem0_oss_llm_base_url=settings.MEM0_OSS_LLM_BASE_URL,
            mem0_oss_embedder_api_key=settings.MEM0_OSS_EMBEDDER_API_KEY,
            mem0_oss_embedder_base_url=settings.MEM0_OSS_EMBEDDER_BASE_URL,
            provider=settings.MEMORY_PROVIDER,
        )

    @property
    def provider_kind(self) -> str:
        if self.provider:
            return self.provider
        return {"hosted": "mem0_hosted", "self_hosted": "mem0_hosted", "oss": "mem0_oss"}.get(
            self.mem0_mode, self.mem0_mode
        )

    @property
    def is_hosted(self) -> bool:
        return self.mem0_mode in {"hosted", "self_hosted"}

    @property
    def mem0_configured(self) -> bool:
        if not self.enabled:
            return False
        if self.provider_kind == "postgres":
            return True
        if self.provider_kind == "disabled":
            return False
        if self.mem0_mode == "oss":
            return True
        return bool(self.mem0_api_key or self.mem0_base_url)


def validate_memory_config(  # noqa: C901, PLR0915 - explicit startup validation
    config: MemoryConfig | None = None,
) -> None:
    resolved = config or MemoryConfig.from_settings()
    if not resolved.enabled:
        return
    for timeout in (resolved.provider_timeout_seconds, resolved.provider_init_timeout_seconds):
        if not math.isfinite(timeout) or timeout <= 0:
            raise RuntimeError("Memory provider timeouts must be finite and positive")
    if resolved.provider_kind not in {"mem0_hosted", "mem0_oss", "postgres", "disabled"}:
        raise RuntimeError("Unsupported MEMORY_PROVIDER")
    if resolved.provider_kind in {"mem0_hosted", "mem0_oss"} and resolved.mem0_mode not in {
        "hosted",
        "self_hosted",
        "oss",
    }:
        raise RuntimeError(f"Unsupported MEM0_MODE={resolved.mem0_mode!r}")
    if resolved.provider_kind == "mem0_oss" and resolved.mem0_mode != "oss":
        raise RuntimeError("MEMORY_PROVIDER conflicts with MEM0_MODE")
    if resolved.provider_kind == "mem0_hosted" and resolved.mem0_mode == "oss":
        raise RuntimeError("MEMORY_PROVIDER conflicts with MEM0_MODE")
    if resolved.provider_kind == "mem0_oss":
        if resolved.mem0_oss_embedding_dimensions < 1:
            raise RuntimeError("MEM0_OSS_EMBEDDING_DIMENSIONS must be positive")
        if not resolved.mem0_oss_collection_name.strip():
            raise RuntimeError("MEM0_OSS_COLLECTION_NAME must not be empty")
        if (
            not resolved.mem0_oss_llm_provider.strip()
            or not resolved.mem0_oss_embedder_provider.strip()
        ):
            raise RuntimeError("OSS Mem0 requires explicit LLM and embedder providers")
        try:
            vector_store_config = json.loads(resolved.mem0_oss_vector_store_config_json or "{}")
        except json.JSONDecodeError as exc:
            raise RuntimeError("MEM0_OSS_VECTOR_STORE_CONFIG_JSON must be a JSON object") from exc
        if not isinstance(vector_store_config, dict):
            raise RuntimeError("MEM0_OSS_VECTOR_STORE_CONFIG_JSON must be a JSON object")
        if resolved.mem0_oss_vector_store_provider.strip().lower() == "qdrant" and not (
            vector_store_config.get("path")
            or (vector_store_config.get("host") and vector_store_config.get("port"))
            or (vector_store_config.get("url") and vector_store_config.get("api_key"))
        ):
            raise RuntimeError(
                "Qdrant memory requires MEM0_OSS_VECTOR_STORE_CONFIG_JSON with "
                "path, host+port, or url+api_key"
            )
    if resolved.default_limit < 1:
        raise RuntimeError("MEMORY_DEFAULT_LIMIT must be at least 1")
    if not 0 <= resolved.min_confidence <= 1:
        raise RuntimeError("MEMORY_MIN_CONFIDENCE must be between 0 and 1")
    if resolved.session_ttl_days < 1:
        raise RuntimeError("MEMORY_SESSION_TTL_DAYS must be at least 1")
    if resolved.top_k < 1:
        raise RuntimeError("MEMORY_TOP_K must be at least 1")
    if not 0 <= resolved.dedup_threshold <= 1:
        raise RuntimeError("MEMORY_DEDUP_THRESHOLD must be between 0 and 1")
    if resolved.context_token_budget < 1:
        raise RuntimeError("MEMORY_CONTEXT_TOKEN_BUDGET must be at least 1")
    if resolved.max_concurrency < 1:
        raise RuntimeError("MEMORY_MAX_CONCURRENCY must be at least 1")
    if resolved.extraction_timeout_seconds <= 0:
        raise RuntimeError("MEMORY_EXTRACTION_TIMEOUT_SECONDS must be positive")
    if resolved.extraction_max_attempts < 1:
        raise RuntimeError("MEMORY_EXTRACTION_MAX_ATTEMPTS must be at least 1")
    if resolved.provider_kind in {"postgres", "disabled"}:
        if resolved.provider_kind == "postgres":
            from backend.modules.rag.config import RagConfig  # noqa: PLC0415 - optional provider validation

            rag = RagConfig.from_settings()
            if (
                not rag.embedding_provider
                or not rag.embedding_model
                or rag.embedding_dimensions < 1
            ):
                raise RuntimeError("Native memory requires a configured RAG embedding model")
        return
    from backend.modules.memory.provider_config import validate_provider_config  # noqa: PLC0415 - avoids configuration cycle

    validate_provider_config(resolved)
