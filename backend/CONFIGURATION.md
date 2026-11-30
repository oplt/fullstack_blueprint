# Configuration ownership and precedence

The application has one architecture. Optional capabilities change deployment
availability and runtime behavior; they do not select a different application
implementation.

## Ownership

- Deployment settings and secrets are environment-owned and validated by
  `core/config.py`.
- Runtime application settings are validated database-backed settings owned by
  the admin module.
- AI, RAG, and memory settings remain owned by their respective modules and
  are projected from the validated deployment settings.
- Capability availability is authoritative in `core/features.py`. The public
  platform metadata endpoint exposes its manifest to clients.
- Rollout feature flags are account-facing runtime data owned by the admin
  module. They never replace server-side authorization or capability checks.
- User preferences remain identity-owned.

## Deterministic precedence

1. Deployment environment values are loaded into `Settings` and validate the
   process configuration.
2. Database-backed runtime settings override the corresponding runtime
   defaults, but cannot change deployment-disabled capability flags or secrets.
3. The capability registry evaluates deployment flags and dependencies.
4. Platform module-pack settings and explicit database overrides select the
   enabled subset from capabilities already available in the deployment.
5. Feature flags may narrow rollout behavior for an authorized user; they can
   never grant access to an unavailable capability or unauthorized resource.
6. Frontends consume the public platform metadata response and do not infer
   authoritative availability independently.

The configuration editor only writes validated `.env` values in development.
It is disabled in production; secret values are redacted in responses and are
not included in audit or application logs.

## Optional Ollama preset

This is a deployment-specific example, not a generic default. Keep model IDs
and dimensions aligned between generation, RAG embeddings, model discovery and
memory.

```dotenv
AI_ENABLED=true
AI_DEFAULT_PROVIDER=openai_compatible
AI_EMBEDDING_PROVIDER=openai_compatible
AI_COMPATIBLE_BASE_URL=http://127.0.0.1:11434/v1
AI_COMPATIBLE_API_KEY=ollama
AI_COMPATIBLE_DEFAULT_MODEL=qwen3.5:4b
AI_COMPATIBLE_EMBEDDING_MODEL=qwen3-embedding:0.6b
AI_COMPATIBLE_API_MODE=chat_completions
AI_COMPATIBLE_REASONING_MODE=auto

RAG_ENABLED=true
RAG_VECTOR_BACKEND=pgvector
RAG_EMBEDDING_PROVIDER=openai_compatible
RAG_EMBEDDING_MODEL=qwen3-embedding:0.6b
RAG_EMBEDDING_DIMENSIONS=1024
RAG_EXPECTED_VECTOR_DIMENSIONS=1024
RAG_EMBEDDING_BATCH_SIZE=16
RAG_EMBEDDING_BATCH_CONCURRENCY=1

MEM0_MODE=oss
MEM0_OSS_LLM_PROVIDER=ollama
MEM0_OSS_LLM_MODEL=qwen3.5:4b
MEM0_OSS_EMBEDDER_PROVIDER=ollama
MEM0_OSS_EMBEDDER_MODEL=qwen3-embedding:0.6b
MEM0_OSS_EMBEDDING_DIMENSIONS=1024
MEM0_OSS_COLLECTION_NAME=blueprint_memory
MEM0_OSS_VECTOR_STORE_PROVIDER=qdrant
MEM0_OSS_VECTOR_STORE_CONFIG_JSON={"host":"localhost","port":6333}

PROCESSING_POLICY=local_only
```

Run the optional Qdrant profile when OSS memory is enabled:

```bash
docker compose -f infra/docker-compose.yml --profile memory up -d qdrant
```

Loopback inference endpoints are trusted. Private LAN and container endpoints
must be listed explicitly in `AI_TRUSTED_INFERENCE_ENDPOINTS` as
`host:port` or full URLs. Environment proxies are disabled for trusted local
inference clients. `local_only` guarantees that the application itself does not
send data to an untrusted transport; it cannot guarantee that the trusted
inference server will not forward prompts externally.

After changing embedding settings, run the resumable reindex command:

```bash
cd backend
uv run python scripts/reindex_rag_embeddings.py --dry-run
uv run python scripts/reindex_rag_embeddings.py
```

Ollama keeps models loaded according to its own server settings. These are
deployment tuning values, not application defaults:

```ini
OLLAMA_KEEP_ALIVE=30m
OLLAMA_NUM_PARALLEL=1
OLLAMA_MAX_LOADED_MODELS=2
OLLAMA_CONTEXT_LENGTH=8192
```

Keep `AI_MAX_CONCURRENT_REQUESTS`, `RAG_EMBEDDING_BATCH_CONCURRENCY`,
`RAG_EMBEDDING_BATCH_SIZE`, `AI_MAX_OUTPUT_TOKENS` and retrieval timeouts within
measured hardware capacity. Multiple API and worker processes multiply the
process-local concurrency budgets.
