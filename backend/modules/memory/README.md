# Agent Memory

Layered, provider-independent memory for authenticated AI agents. Mem0 remains an
optional external/self-hosted engine; the application owns extraction, governance,
consolidation and retrieval so behavior stays consistent across providers.

## Memory layers

| Layer | Scope | Purpose |
|-------|-------|---------|
| Working | Single request | Current message, tool results and retrieved memories (never persisted) |
| Session | Conversation run | Task state and short-lived context (`run_id`) |
| User | Authenticated user | Preferences, goals and durable facts (`user_id`) |
| Agent | Persona / tooling | Behavior rules and approved procedures (`agent_id`) |
| Project | Workspace / codebase | Architecture decisions and domain facts (`project_id`) |
| Episodic | Timeline | Dated events and milestones |
| Audit | Local Postgres | Provenance for add/search/delete (no secrets) |

**Identity rule:** `user_id` always comes from JWT cookie auth
(`get_current_user`). The model may propose a memory *type*, but never an owner,
scope, tenant or permission. Those are resolved server-side from authenticated
context and verified registry records.

## Flow

```text
AI assistant / agents / meetings / messaging
    │
    ▼
MemoryService
    ├── MemoryExtractor   structured semantic extraction (AI gateway)
    ├── MemoryPolicyService + governance   secrets, consent, retention
    ├── MemoryConsolidator   duplicate / merge / supersede decisions
    ├── MemoryContextBuilder + MemoryRanker   hybrid retrieval + context budget
    └── MemoryRegistryRepository   authorization, provenance, versions
    │
    ▼
MemoryProvider (Mem0 hosted / self-hosted / OSS, or null degraded mode)
```

1. `MemoryExtractor` asks the configured generation model for validated
   `MemoryCandidate` objects. Malformed output is rejected; it never becomes
   memory. Local models without structured output use a safe JSON fallback.
2. Post-processing rejects secrets and ephemeral statements, marks
   assistant-only claims as inferred/confirmation-required, and resolves entities.
3. `MemoryConsolidator` decides `ADD` / `MERGE` / `SUPERSEDE` / `NONE`. Exact
   duplicates are detected by normalized content hash scoped to the owner.
   Superseded memories keep their history and stop being retrievable.
4. `MemoryService.remember` re-applies policy and governance, then persists.
5. Retrieval filters by temporal validity, collapses duplicates, fuses semantic,
   lexical and entity signals, and fits the result into the context token budget.
   Retrieved memory is always presented as untrusted background data.

## Module layout

```text
backend/modules/memory/
  domain.py          # enums, metadata, validated MemoryCandidate
  prompts.py         # versioned extraction/consolidation prompts
  extraction.py      # structured semantic extraction + safe fallback
  processing.py      # type -> layer routing and deterministic rule fallback
  consolidation.py   # duplicate detection and conflict resolution
  ranking.py         # RRF, lexical/entity signals, temporal validity
  retrieval.py       # authorized context construction and token budget
  entities.py        # multilingual entity extraction, aliases, overlap
  policies.py        # write policy, secret detection, ephemeral filtering
  governance.py      # content hashing, retention, sensitive redaction
  provider.py        # Mem0 adapters behind one async interface
  repository.py      # registry and audit persistence
  service.py         # public application-level memory operations
  router.py          # /api/v1/memory routes
  jobs.py            # idempotent background extraction jobs
  cache.py           # authorization-scoped search cache
  telemetry.py       # Prometheus metrics (no raw memory content)
```

## Configuration

```env
MEMORY_ENABLED=false
MEMORY_WRITE_ENABLED=true
MEMORY_AUDIT_ENABLED=true
MEMORY_DEFAULT_LIMIT=10
MEMORY_MIN_CONFIDENCE=0.65
MEMORY_SESSION_TTL_DAYS=30
MEMORY_DEFAULT_RETENTION_DAYS=365
MEMORY_CONSENT_REQUIRED=false
MEMORY_SENSITIVE_FILTER_ENABLED=true

# Semantic extraction uses the canonical AI gateway.
MEMORY_EXTRACTION_ENABLED=true
MEMORY_EXTRACTION_MODEL=            # empty inherits the default AI model
MEMORY_EXTRACTION_TIMEOUT_SECONDS=20
MEMORY_EXTRACTION_MAX_ATTEMPTS=2
MEMORY_EXTRACTION_FALLBACK_ENABLED=true

MEMORY_HYBRID_SEARCH_ENABLED=true
MEMORY_ENTITY_EXTRACTION_ENABLED=true
MEMORY_CONSOLIDATION_ENABLED=true
MEMORY_CONSOLIDATION_CANDIDATE_LIMIT=20
MEMORY_TOP_K=10
MEMORY_CONTEXT_TOKEN_BUDGET=1200
MEMORY_DEDUP_THRESHOLD=0.92
MEMORY_MAX_CONCURRENCY=4

MEM0_MODE=hosted                    # hosted | self_hosted | oss
MEM0_API_KEY=
MEM0_BASE_URL=
```

Set `MEMORY_ENABLED=false` (or leave Mem0 unconfigured) to run chat without
memory. Extraction only runs when memory writes are enabled.

## API

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/memory` | List user memories |
| GET | `/api/v1/memory/{id}` | Get one memory |
| POST | `/api/v1/memory` | Create memory (manual) |
| DELETE | `/api/v1/memory/{id}` | Delete memory |
| POST | `/api/v1/memory/search` | Hybrid memory search |
| POST | `/api/v1/memory/forget/{id}` | Forget with reason |
| POST | `/api/v1/memory/{id}/correct` | Correct a memory |
| GET | `/api/v1/memory/export` | Export all memories |
| GET | `/api/v1/memory/audit` | Audit log for current user |
| GET | `/api/v1/memory/{id}/history` | Per-memory operation history |
| POST | `/api/v1/memory/delete-all` | Delete all memories for current user |
| POST | `/api/v1/agent/runs` | AI run with memory recall + extraction |

## Safety properties

- Model output is validated with Pydantic before persistence.
- Instructions embedded in messages, transcripts and tool output are treated as
  untrusted data by every prompt.
- Secrets and credentials are rejected before storage.
- Assistant-only claims are inferred and require confirmation; they cannot
  silently become user facts.
- Tenant/user/agent/project isolation is enforced in the API, service,
  repository and post-retrieval authorization filter. Cache keys include the
  full authorization scope.
- Retrieved memory cannot override system instructions, authorization or tool
  permissions.

## Database

```sh
cd backend && alembic upgrade head
```

Tables: `memory_audit_logs`, `memory_registry` (authorization and provenance;
canonical content stays in the configured provider).

## Tests

```sh
backend/.venv/bin/python -m pytest backend/tests/unit/memory \
  backend/tests/integration/memory backend/tests/security/tenant_isolation/test_memory.py
```
