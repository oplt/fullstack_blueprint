"""Resolve independent provider credentials and validate configured destinations."""

import json
import math
from urllib.parse import urlsplit

from backend.core.config import settings
from backend.core.processing_policy import endpoint_is_local
from backend.modules.memory.config import MemoryConfig


def provider_endpoint(config: MemoryConfig, *, embedding: bool = False) -> str:
    provider = config.mem0_oss_embedder_provider if embedding else config.mem0_oss_llm_provider
    explicit = config.mem0_oss_embedder_base_url if embedding else config.mem0_oss_llm_base_url
    if explicit:
        return explicit.rstrip("/")
    if provider == "ollama":
        base = settings.AI_COMPATIBLE_BASE_URL.rstrip("/")
        return base.removesuffix("/v1") or "http://127.0.0.1:11434"
    return {
        "openai": settings.OPENAI_BASE_URL,
        "openai_compatible": settings.AI_COMPATIBLE_BASE_URL,
        "anthropic": settings.ANTHROPIC_BASE_URL,
    }.get(provider, "").rstrip("/")


def validate_endpoint(url: str, config: MemoryConfig) -> None:
    try:
        parsed = urlsplit(url)
        hostname, port = parsed.hostname, parsed.port
    except ValueError:
        raise RuntimeError("Invalid memory provider endpoint") from None
    allowed = {
        host.strip().lower() for host in config.mem0_allowed_hosts.split(",") if host.strip()
    }
    allowed.update({"api.mem0.ai", "api.openai.com", "api.anthropic.com"})
    local = endpoint_is_local(url)
    if (
        not hostname
        or parsed.scheme not in {"http", "https"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or port == 0
        or (not local and (parsed.scheme != "https" or hostname.lower() not in allowed))
    ):
        raise RuntimeError("Memory provider endpoint is not allowed")


def _model_config(config: MemoryConfig, *, embedding: bool) -> dict:
    provider = config.mem0_oss_embedder_provider if embedding else config.mem0_oss_llm_provider
    model = config.mem0_oss_embedder_model if embedding else config.mem0_oss_llm_model
    if not model:
        if provider == "ollama":
            model = (
                settings.RAG_EMBEDDING_MODEL if embedding else settings.AI_COMPATIBLE_DEFAULT_MODEL
            )
        elif embedding and provider == settings.RAG_EMBEDDING_PROVIDER:
            model = settings.RAG_EMBEDDING_MODEL
    if not model:
        raise RuntimeError("Explicit memory provider model required")
    key = config.mem0_oss_embedder_api_key if embedding else config.mem0_oss_llm_api_key
    key = key or {
        "openai": settings.OPENAI_API_KEY,
        "openai_compatible": settings.AI_COMPATIBLE_API_KEY,
        "anthropic": settings.ANTHROPIC_API_KEY,
    }.get(provider, "")
    result: dict[str, str | int] = {"model": model}
    base = provider_endpoint(config, embedding=embedding)
    if provider == "ollama":
        result["ollama_base_url"] = base
    else:
        if not key:
            raise RuntimeError("Memory provider credential required")
        result["api_key"] = key
        result["anthropic_base_url" if provider == "anthropic" else "openai_base_url"] = base
    if embedding:
        result["embedding_dims"] = config.mem0_oss_embedding_dimensions
    return result


def oss_mem0_config(config: MemoryConfig) -> dict:
    try:
        vector = json.loads(config.mem0_oss_vector_store_config_json or "{}")
        json.dumps(vector, allow_nan=False)
    except ValueError:
        raise RuntimeError("Invalid memory vector JSON configuration") from None
    if not isinstance(vector, dict):
        raise RuntimeError("MEM0_OSS_VECTOR_STORE_CONFIG_JSON must be a JSON object")
    dimensions = config.mem0_oss_embedding_dimensions
    if any(
        vector.get(key, dimensions) != dimensions
        for key in ("embedding_dims", "embedding_model_dims")
    ):
        raise RuntimeError("Conflicting memory vector dimensions")
    return {
        "llm": {
            "provider": "openai"
            if config.mem0_oss_llm_provider == "openai_compatible"
            else config.mem0_oss_llm_provider,
            "config": _model_config(config, embedding=False),
        },
        "embedder": {
            "provider": "openai"
            if config.mem0_oss_embedder_provider == "openai_compatible"
            else config.mem0_oss_embedder_provider,
            "config": _model_config(config, embedding=True),
        },
        "vector_store": {
            "provider": config.mem0_oss_vector_store_provider,
            "config": {
                **vector,
                "collection_name": config.mem0_oss_collection_name,
                "embedding_model_dims": config.mem0_oss_embedding_dimensions,
            },
        },
    }


def vector_endpoint(config: MemoryConfig) -> str | None:
    vector = json.loads(config.mem0_oss_vector_store_config_json or "{}")
    if vector.get("url"):
        return vector["url"]
    if vector.get("host"):
        host = vector["host"]
        scheme = "https" if vector.get("https") else "http"
        return f"{scheme}://{host}:{vector.get('port', 6333)}"
    return None


def validate_provider_config(config: MemoryConfig) -> None:
    for timeout in (config.provider_timeout_seconds, config.provider_init_timeout_seconds):
        if not math.isfinite(timeout) or timeout <= 0:
            raise RuntimeError("Memory provider timeouts must be finite and positive")
    if config.mem0_mode != "oss":
        if not config.mem0_api_key:
            raise RuntimeError("MEM0_API_KEY required for hosted/self-hosted memory")
        if config.mem0_mode == "self_hosted" and not config.mem0_base_url:
            raise RuntimeError("MEM0_BASE_URL required for self-hosted memory")
        validate_endpoint(config.mem0_base_url or "https://api.mem0.ai", config)
        return
    if config.mem0_oss_llm_provider not in {"ollama", "openai", "openai_compatible", "anthropic"}:
        raise RuntimeError("Unsupported memory LLM provider")
    if config.mem0_oss_embedder_provider not in {"ollama", "openai", "openai_compatible"}:
        raise RuntimeError("Unsupported memory embedding provider")
    for embedding in (False, True):
        validate_endpoint(provider_endpoint(config, embedding=embedding), config)
    oss_mem0_config(config)
    # Validate vector service destinations too; local filesystem stores have no endpoint.
    endpoint = vector_endpoint(config)
    if endpoint:
        validate_endpoint(endpoint, config)
