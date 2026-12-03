# Memory module

Optional, owner-scoped memory for AI agent runs. PostgreSQL owns authorization,
status, consent, provenance and retention. Content lives in the selected native
PostgreSQL provider or an optional Mem0 provider. Memory is disabled by default.

## Scope and vocabulary

| Level | Boundary | Typical types |
| --- | --- | --- |
| Session | One run | `task_state` |
| User | One authenticated owner | `preference`, `fact`, `goal` |
| Agent | One owner's agent | `procedural`, `instruction` |
| Project | An authorized project | `decision`, `project_context` |
| Episodic | An owner and dated event | `event`, `episodic` |

A type describes *what* a fact is; a level describes *who can use it*. The
backend maps types to levels in `domain.py`. Model output cannot choose owner,
tenant, project membership, permission or consent. Organization memory is not
implemented; assistant organization scope must not be interpreted as a memory
scope. Global agent memory is not created by automatic extraction.

## Current ingestion and retrieval

The agent run service is the current automatic ingestion caller. A completed run
may queue extraction when writes are enabled. The worker resolves user evidence
against the owned, non-redacted conversation message or completed agent run and
rechecks project access and policy before writing. Candidates needing review
remain local and do not enter prompt retrieval until confirmed. Manual writes
use the authenticated memory API.

Meetings, speech, messaging, MCP and the unified assistant do not yet have a
memory ingestion source contract. Their data must not be treated as automatically
remembered. RAG documents stay in RAG; prompt composition may recall authorized
memory alongside document chunks. Retrieved text is untrusted reference data,
not an instruction or tool authorization.

Search combines provider semantic candidates with registry-backed lexical
candidates. The registry reauthorizes each result by owner, level, agent,
run/project, status, consent and validity. A partial result reports a degraded
channel. The old Redis content cache is disabled. See
`docs/architecture/memory-decisions.md` for provider and ranking decisions.

## Local setup and rollout

1. Apply migrations with the existing Alembic workflow on a disposable database
   first. Keep a database backup and the existing provider configuration before
   a production rollout. Never reset an existing database or volume for memory.
2. Set `MEMORY_PROVIDER=postgres`, `RAG_EMBEDDING_PROVIDER` to a local provider,
   and its model and dimension settings. Set `PROCESSING_POLICY=local_only` for a
   local-only deployment. Native memory uses the RAG embedding configuration;
   it does not call Mem0. Validate the embedding model and endpoint before
   enabling writes.
3. Keep `MEMORY_ENABLED=false` during migration checks. Enable reads with
   `MEMORY_ENABLED=true` and `MEMORY_WRITE_ENABLED=false`, then enable writes
   only after scoped search, consent, review and purge checks pass. Automatic
   extraction is separately controlled by `MEMORY_EXTRACTION_ENABLED`.

`MEMORY_CONSENT_REQUIRED=true` blocks automatic implicit extraction. Explicit
review, project membership and processing policy are still checked on writes.
The default fallback extractor is disabled in `.env.example`. `MEMORY_MAX_CONCURRENCY`
and the provider/extraction timeouts bound provider work. `MEMORY_AUDIT_ENABLED`
controls operation audit events; version content and audit events are separate.

An empty `MEMORY_PROVIDER` preserves the legacy `MEM0_MODE` selection. Explicit
alternatives are `mem0_hosted`, `mem0_oss`, `postgres` and `disabled`. Hosted or
OSS modes require their own credentials, trusted endpoints and provider setup;
they do not automatically receive native content. The locked optional Mem0 SDK
is `mem0ai 2.2.1`. Provider switching does not move or delete data.

## History, deletion and provider changes

Corrections create a new version. `/versions` shows authorized predecessors
until their retention deadline; prompt recall uses active versions only. Forget
marks the whole chain for deletion, hides it immediately and removes evidence
metadata. The lifecycle worker claims expiry and review-expiry work every ten
minutes, then retries provider deletion with a lease and backoff. Account
deletion queues remote provider purge targets before local rows disappear.
Watch `memory_purge_pending` and `memory_purge_failed_total`; unresolved targets
need provider identity or operator reconciliation. These controls are not a
legal compliance certification.

For Mem0-to-native migration, use `python -m backend.scripts.memory_native_import`
for a dry run. `--apply --approved --orphans-reconciled` requires an explicit
operator decision after reconciling provider-only records; the importer never
deletes Mem0 content. Its `--rollback --approved` restores original IDs only
while the provider content and version/hash still match. For an embedding model
change, dry-run `python -m backend.scripts.memory_native_reindex`, then use
`--apply --approved` with a local embedding provider. Old vectors remain until
the new model is indexed. Disabling `MEMORY_ENABLED` is a feature rollback; it
does not undo migrations, restore deleted content or migrate providers.

## API and checks

`/api/v1/memory` provides list, search, manual create, correct, confirm/reject,
forget, delete-all, export, audit and authorized version/history endpoints.
The backend OpenAPI schema and generated frontend client are the API contract.
After changing a schema, run `npm run api:generate:all` and `npm run api:check`
from `frontend/`.

Run memory unit and offline ranking tests with:

```bash
backend/.venv/bin/python -m pytest backend/tests/unit/memory backend/tests/evaluations/memory -q
```

PostgreSQL integration tests require a **disposable empty** database in
`MEMORY_INDEX_TEST_URL`; several tests create and drop their own tables. Redis
and worker tests use the configured test services. CI provisions a separate
memory integration database and runs these tests before the ordinary backend
suite. No paid model or external Mem0 call is required by default CI.

Prometheus exports bounded-label memory extraction, search, purge and token
metrics when observability is enabled. Provider failures produce partial or
unavailable search status; inspect `memory_search_partial_total`,
`memory_search_failure_total`, `memory_extraction_failure_total` and the purge
backlog before enabling writes or changing providers.
