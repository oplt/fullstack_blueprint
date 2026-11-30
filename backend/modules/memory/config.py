from __future__ import annotations

import json
from dataclasses import dataclass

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
    mem0_api_key: str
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
            mem0_mode=settings.MEM0_MODE,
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
        )

    @property
    def is_hosted(self) -> bool:
        return self.mem0_mode in {"hosted", "self_hosted"}

    @property
    def mem0_configured(self) -> bool:
        if not self.enabled:
            return False
        if self.mem0_mode == "oss":
            return True
        return bool(self.mem0_api_key or self.mem0_base_url)


def validate_memory_config(  # noqa: C901 - explicit startup validation
    config: MemoryConfig | None = None,
) -> None:
    resolved = config or MemoryConfig.from_settings()
    if not resolved.enabled:
        return
    if resolved.mem0_mode not in {"hosted", "self_hosted", "oss"}:
        raise RuntimeError(f"Unsupported MEM0_MODE={resolved.mem0_mode!r}")
    if resolved.mem0_mode == "oss":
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
