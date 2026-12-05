# Memory architecture decisions

## Mem0 stays optional

Mem0 is a memory engine, not the application's source of truth for ownership,
policy or provenance. The application keeps a provider-neutral `MemoryProvider`
surface (native PostgreSQL/pgvector, hosted Mem0, self-hosted/OSS Mem0,
degraded null mode). Provider
selection is configuration-driven so an installation can run without any
external memory transmission. Enabling an external provider is an explicit
deployment decision; switching modes never silently forwards existing content.

## PostgreSQL is the native registry

`memory_registry` and `memory_audit_logs` are authoritative for authorization,
provenance, status, retention and version references. Canonical memory content is
authoritative in the selected provider: local PostgreSQL text for native mode or
the configured Mem0 instance for external mode. This avoids two competing
content sources of truth. Retrieval always re-authorizes provider rows against
the registry, so a provider response alone cannot grant access.

## The application owns extraction and governance

Regex extraction was replaced with validated structured extraction through the
canonical AI gateway. The application owns:

- prompt versioning (`memory/prompts.py`),
- candidate validation and secret filtering,
- server-side scope resolution (never model-supplied identity),
- consolidation decisions,
- retrieval ranking and context budgeting,
- consent, retention and deletion semantics.

Mem0 is invoked with non-inferring persistence so Mem0 and the application do not
independently extract and consolidate the same input.

## Consolidation is conservative and reversible

Consolidation uses exact scoped identity first, then a bounded structured
relation classifier through the canonical AI gateway. Token overlap is candidate
generation only. The classifier distinguishes equivalent, extending,
contradicting, unrelated and uncertain facts. Subject, predicate, value,
qualifiers and exact evidence spans are validated independently for both facts;
targets must belong to the authorized candidate pool. Validity intervals must
overlap for a conflict, and equivalent facts must have the same validity.

Only equivalent facts can skip a new write. Extensions and contradictions are
added separately with relation provenance; uncertain judgments and failures are
additive. Model output never triggers automatic merge, supersession or deletion.
The explicit correction workflow remains responsible for verified corrections.
Pending and inferred candidates do not participate. Historical events accumulate
and identical text at different validity periods remains distinct. Recall exposes
`provenance.conflicts_with` when linked alternatives are returned together.

Candidates combine provider semantic search with an independent registry-owned
lexical and subject/predicate lookup. Migration **0028**, following **0027**, adds
`memory_candidate_keys`: a cascading registry foreign key, composite primary key
and reverse lookup index. Keys are hashes of user-namespaced tokens/identities;
no duplicate canonical content is stored. These hashes are derived personal data,
not encryption. Scope, active status, type and expiry are checked before LIMIT,
then provider content is reauthorized and hash-checked before model submission.
Deletion tombstones remove the derived keys in the same transaction.

New active writes populate lexical keys; canonical identity keys are populated
when semantic consolidation resolves an identity. Legacy rows remain eligible
through provider semantic search, but migration does not fetch private provider
content or fabricate a backfill. Legacy lexical coverage therefore grows with
new writes. The index is disposable derived data; downgrading 0028 removes only
these keys. Roll back application code before downgrading; disabling
`MEMORY_CONSOLIDATION_ENABLED` stops model consolidation but leaves indexing on.
No new dependency, provider, frontend contract or configuration flag is required.

Each consolidation has at most eight candidates per retrieval channel and eight
model comparisons, bounded input size, one identity call (600 output tokens),
one relation call (2400 output tokens), and configured extraction deadlines/model
selection. The gateway applies the current processing policy. These calls use the
configured model and can incur its normal cost. Multilingual unit fixtures test
validation of EN/NL/FR/TR judgments; they are not live-model quality measurements.

## Hybrid recall and failure semantics (P1-02)

Recall now retrieves independent provider-ranked and local lexical candidates.
The lexical channel reuses the hashed `memory_candidate_keys` index from 0028,
with scope, active state, expiry and current validity applied before SQL LIMIT.
Each level/channel overfetches `min(50, max(30, 3 * requested_limit))` candidates.
The provider hydrates lexical IDs independently of its vector top-k. Database
queries are serial; only provider I/O runs concurrently. Search I/O shares the
configured `MEMORY_MAX_CONCURRENCY` budget per worker event loop, with a five-second
deadline including queue wait for each call. Registry authorization and canonical
content-hash validation are batched after provider reads.

The service merges, deduplicates, fuses and ranks once, then applies the final
limit once. Exact duplicates preserve both source ranks and the strongest valid
provider signal. `channel_ranks` and unnormalized `fusion_score` describe the
actual retrieved channels. `score` remains the raw provider score;
`ranking_score` is the final ordering score, and `relevance_score` is the absolute
signal used by prompt selection. Zero/missing/nonfinite scores earn no semantic
rank credit. Declared cosine distance converts to similarity; scores are never
normalized by the strongest returned hit.

The pinned OSS SDK returns bounded composite relevance, not raw cosine. The
[official hosted search contract](https://github.com/mem0ai/mem0/blob/main/docs/api-reference/memory/search-memories.mdx)
also defines its combined score in [0, 1]. Those adapters declare `relevance`;
custom hosted endpoints remain `opaque`. Opaque scores can retain a provider
rank, but never fabricate absolute relevance. Metadata priors only refine actual
relevance; project context can boost a relevant in-scope fact, with no fixed
personal/project level priority. Question words do not count as lexical evidence.
The prompt builder preserves the service's order and applies a 0.15 relevance
floor, without running a second ranking pass. List/management behavior has no
prompt relevance floor. Unknown custom-provider scores need lexical support for
prompt inclusion; score calibration is not inferred from their magnitude.

`MemoryService.search` returns an explicit `ok`, `partial`, `unavailable` or
`disabled` outcome. The existing `recall` list interface is retained, raising 503
on unavailability. Search HTTP responses preserve the list body and expose
`X-Memory-Search-Status: ok|partial` (also exposed through CORS). The UI warns on
partial results, including an incomplete empty result. Disabled HTTP endpoints
retain their existing 503 behavior; disabled assistant memory is an intentional
empty result. Partial/unavailable assistant retrieval is degraded, preserving
successful hits where available. Degraded results are never cached as complete
no-hit results. Cache version `hybrid-v2` preserves validated ranking fields and
reauthorizes cached content at read time.

No additional migration, dependency or model call is introduced by P1-02.
Migration 0028 is required for the local channel. Existing legacy rows without
derived keys still rely on provider retrieval until indexed; no legacy private
content is fetched automatically. `MEMORY_HYBRID_SEARCH_ENABLED=false` selects
provider-only retrieval. Rollback uses the prior application version and its
separate cache namespace; no canonical data is removed.

Verification on 2026-12-02 includes memory unit/contract tests, focused tenant
read-isolation tests, UI/API status tests, and disposable PostgreSQL index tests.
Results: 159 selected backend tests, two PostgreSQL tests and five frontend tests
passed. The backend selection excluded
`test_agent_memory_metadata_cannot_change_owner_or_global_scope`, which exercises
the older arbitrary-write-metadata contract already rejected before P1-02; it
was not counted as passing. Scoped lint/format/type checks, API generation/check
and the frontend design-system check passed. Full repository quality gates and
live provider quality evaluations were not run for this scoped change.
The controlled PostgreSQL fixture uses 100 synthetic records, two warm-up queries
and 20 measured identifier queries. Its deliberately incomplete provider fixture
returns no target IDs: provider-only Recall@5 is 0/20; independent candidate and
hybrid recall recover 20/20, prompt Recall@10 is 20/20, and provider-degraded
lexical fallback also recovers the target. The latest local run measured
search-and-rank p50/p95 of about **5.9/6.6 ms** with zero cross-owner leakage.
This measurement includes real PostgreSQL index reads and deterministic provider
hydration/ranking, not network embedding calls, live model quality, full
application authorization, production concurrency or an SLA. Reproduce with:

```bash
MEMORY_INDEX_TEST_URL=<disposable-postgresql-asyncpg-url> \
  backend/.venv/bin/python -m pytest \
  backend/tests/integration/memory/test_hybrid_search.py -q -s
```

## Canonical metadata and source provenance (P1-03)

Migration **0029**, after 0028, adds canonical `occurred_at`,
`last_confirmed_at`, `importance` and `entities_json` fields. Existing records keep
their content, provenance and revision lineage; event/confirmation dates remain
unknown rather than being fabricated. New records validate timezone-aware dates
and normalize them to UTC. Occurrence time is independent of validity, so a future
appointment can be recalled now. Explicit expiry is capped by configured retention;
an empty validity interval is rejected. Manual writes can provide validity/event
dates, but confirmation time, version and lineage remain server-owned.

All read paths, including cache hits, hydrate source, privacy, consent, type,
confidence, importance, entities, event/confirmation dates and revision from the
registry, replacing provider claims. Unknown legacy sources use `legacy`.
Cache namespace `metadata-v3` prevents reuse of rankings computed from older
provider-owned metadata.
Provider content-hash mismatches are rejected and durably quarantined through an
independent local transaction, without committing the caller's unit of work.
The cache is invalidated afterward. Quarantine does not purge canonical content.

Automatic chat evidence is loaded from an owned, non-redacted user message and
owned conversation. Completed agent runs can supply user-role input spans when
owner, agent and execution scope match. Evidence records retain exact quotes,
source IDs, source kind and a content-derived revision hash. Missing, mismatched,
redacted or unauthorized referenced sources stop extraction before a model call.
Project evidence requires matching durable project context; missing project
context is rejected rather than promoted into personal provenance. Unsupported
source layouts fail closed. Meeting/messaging/MCP source labels are defined, but
their ingestion adapters and source-edit invalidation remain P1-09 work.

Model-invented source IDs are discarded. Evidence proves source provenance, not
entailment; automatic candidates still require confirmation. Registry provenance
retains the actual extraction provider/model, `memory-v2` prompt version,
inference/review flags and bounded confidence rationale. Provider metadata uses an
explicit projection: private evidence, source-reference IDs, provenance and free
metadata are not sent upstream. Secret-bearing/excessive provenance and reserved
identity keys are rejected, including nested keys. Add audits contain state and
revision markers instead of private memory metadata.

Correction increments the revision and preserves source evidence (including
multiple evidence entries), original source reference, privacy, event time and
absolute expiry. Re-observation does not extend TTL. Reusing an external ID with
a different revision/lineage is rejected. This records revision integrity; it
does not replace the P0 external-write journal or make concurrent corrections
crash-atomic. Complete recoverable content history remains P1-08 work.

Intentional HTTP contract tightening: public writes are manual claims and cannot
submit `source_ref` or impersonate another source kind. Invalid source/date inputs
receive 422; retention errors are reported without private exception details.
API responses include canonical event time; generated OpenAPI/TypeScript remain
synchronized. Apply 0029 before the new application code. To roll back, restore
the previous application first; downgrading 0029 removes only its four new fields,
so export those fields first if they must be retained. No canonical content or
prior migration is reset.

Verification covers SQL-backed source ownership/role/redaction checks, cache/API
round trips, future events, private provider projections, correction lineage,
and disposable PostgreSQL upgrade/downgrade plus durable quarantine. Live model
quality and the full historical migration chain were not evaluated here.
The final selection passed 177 backend tests (the same legacy arbitrary-metadata
write-contract test noted under P1-02 was excluded), plus the PostgreSQL metadata
migration/quarantine test. Scoped lint, formatting, backend/frontend type checks
and regenerated API contract checks passed.

## Owner management and review (P1-04)

Lists count and paginate authorized registry rows in stable creation-time/ID
order, independently of provider search limits. Content availability is separate
from the row count. Hydration uses bounded batches and accepts provider content
only when the returned ID matches the registry's external ID; canonical metadata
always comes from the registry.

Export streams NDJSON across owned, accessible agents, projects, sessions and
retained states without deduplicating equal content. Its final summary reports
missing content or an interrupted stream as partial. Failure before the first
record returns 503; an empty successful export still has a manifest and summary.
Provider outages do not block locally staged proposal content. Export covers
retained revisions and evidence; reconstructing physically removed historical
content remains P1-08 work.

The workspace provides state/scope filters, a session run selector, versioned
confirm/reject and correction actions, deletion retry status and export feedback.
Queries include actor identity and scope, and scope changes cancel stale search.
Mutation results are checked before displaying success. Generated API contracts
declare the export's NDJSON format.

## Provider contract and lifecycle (P1-05)

The provider facade remains optional and does no SDK work in its constructor.
One adapter per immutable configuration and event loop owns the SDK resources;
initialization is shared across concurrent callers. API startup warms it, while
worker jobs initialize it lazily on the persistent worker loop. Both lifecycles
close provider HTTP pools and OSS history/vector/model clients. Initialization
and calls have separate deadlines; the concurrency budget covers reads and
mutations, including outstanding SDK work after a caller times out. Synchronous
OSS construction runs in a thread. Its thread cannot be forcibly stopped on
timeout; retained ownership permits cleanup when it returns
while the worker loop remains alive.

The locked Mem0 2.2.1 hosted SDK resolves organization/project scope from the API
key. Configured `MEM0_ORG_ID`/`MEM0_PROJECT_ID` are assertions checked against an
async ping, not per-request tenant overrides. A small SDK subclass consumes that
validated response to avoid its unbounded synchronous constructor ping. Requests
carry explicit entity filters and application metadata, and writes always use
`infer=False`. Hosted listing uses `page`/`page_size`; continuation URLs are never
followed. Provider mutations are never automatically replayed.

Empty results, missing IDs, malformed responses, authentication/rate-limit
failures, unavailable services and unknown write outcomes have distinct safe
errors. Read failures and calls that have not dispatched may be retryable. An
absent provider cannot masquerade as an empty successful read. Provider payloads
and private exception bodies are not exposed through application errors. SDK logs
are not forwarded because its DEBUG output includes raw memory content;
application telemetry and safe errors provide diagnostics.

OSS supports the application's Ollama, OpenAI, OpenAI-compatible and Anthropic
LLM configurations; embeddings support the first three. Compatible configurations
map to the SDK's OpenAI adapter. Independent memory LLM/embedder key and endpoint
overrides are available; fallback credentials come from the selected provider.
Cloud models require explicit memory model names, except a matching RAG embedding
configuration. Endpoint overrides and remote vector stores obey processing policy.
Non-local endpoints require HTTPS and an official or explicitly allowed hostname.
Private/container endpoints require the existing trusted inference endpoint list.
Invalid JSON, nonfinite timeouts and conflicting vector dimensions fail validation.
SDK capabilities and a hashed configuration identity are available to callers;
`available` indicates configuration, while actual calls establish readiness.

Contract tests exercise the locked hosted SDK through mocked HTTP and the OSS SDK
through in-memory Qdrant plus a mocked embedding transport. Live provider/model
quality and deployment connectivity require separate environment-specific checks.

## Search cache and prompt context (P1-06)

Memory search reads the provider and authorizes every result against the current
registry, consent, expiry and project membership. The previous Redis search cache
is disabled: it stored raw content and could be repopulated with stale results
while a write committed. Existing keys expire under their configured 60-second
TTL; write paths still delete legacy keys. A future cache must use durable
generation/version checks and store no raw memory text.

Prompt packing serializes memories as JSON reference data, escapes delimiter
characters, removes control/format characters and counts the entire UTF-8 byte
representation as a conservative token upper bound. Only IDs actually packed are
returned as retrieved references. Citations require the authorized registry ID,
so provider-supplied IDs cannot become citation labels. Agent prompt
composition shares the configured
context budget between memories and RAG documents, subtracting the retrieval
query and reserving 512 byte units for other prompt overhead; the RAG answer path
also applies its model-aware budget before
generation. Memory text stays in the user/reference context and has no authority
to change tool approvals or application policy.

## Native PostgreSQL memory (P1-07)

`MEMORY_PROVIDER=postgres` selects the optional native engine. Empty
`MEMORY_PROVIDER` preserves the existing `MEM0_MODE` choice, and
`mem0_hosted`/`mem0_oss` remain explicit alternatives. The default stays on the
legacy choice; there is no automatic Mem0 migration or provider upload. Native
mode uses the existing RAG embedding provider/model/dimension identity. Its
embedding endpoint is checked against the current processing policy before an
embedding call. Local native content reads remain available when remote
embeddings are forbidden. Native storage never invokes Mem0 inference.

The registry remains the sole owner of status, scope, consent, validity and
version. Revision 0031 adds canonical text with a generated `simple` full-text
column, versioned variable-dimension embeddings and entity links keyed by its
stable registry UUID. A memory write prepares and validates the embedding first,
then commits registry, text, embedding, entity links, derived candidate keys and
audit in one transaction. Embedding failure leaves no active row. Pending review
stays local without an embedding; confirmation makes the registry transition and
native content write in one transaction. Deletion removes native content and
derived vectors in the same transaction as the registry state change.

Native semantic and full-text queries apply owner, level, agent/session/project,
status, consent and validity predicates in SQL before their candidate limits.
Only embeddings with the current complete model identity, dimension, registry
version and content hash participate in semantic search. A failed embedding
query can leave lexical results marked partial. Search uses exact cosine distance
over the scoped set; no HNSW index is created for a model/dimension the migration
cannot know.

P2-03 EXPLAIN (ANALYZE, BUFFERS) verification on the disposable pgvector 18 image
used 1536-dimensional vectors and the real join/scope shape: 10k active rows for
one tenant took about 72 ms; 100k active rows for one tenant took about
930-937 ms; and a 1k-row tenant inside 199k total rows took about 47 ms. The
large single-tenant plan was an exact scan with a top-N sort over 100k rows, and
the selective tenant plan used the owner index followed by bounded hydration.
The fixture used synthetic identical vectors and a single-node local database;
it does not establish production latency, concurrency, recall or high-cardinality
tenant distributions. No ANN index is justified from this evidence alone. Add a
model-specific HNSW/expression/partial index only after a production-like
dimension/scope/volume plan and recall evaluation show exact search misses an
explicit SLO.

A model switch that leaves even one active memory without a matching vector
blocks semantic results for that authorized scope; lexical search remains
available as a partial result. Run `python -m backend.scripts.memory_native_reindex`
for a dry-run count, then `--apply --approved` with a local embedding provider to
add vectors for the configured model. Reindexing checks the stored content hash
and locks each registry row before writing; previous model vectors remain intact.
Rerun the dry run after concurrent writes or an interrupted reindex.

Native mode refuses to serve an installation with active or retained legacy Mem0
rows. `python -m backend.scripts.memory_native_import` dry-runs a hash/ID check;
`--apply --approved --orphans-reconciled` imports one row per transaction with a
provider-instance, hash and version checkpoint. The tool requires a local
embedding provider, never deletes Mem0 data, and stops on a concurrent row
change. Provider-only orphan records must be reconciled separately before the
operator supplies the flag; the application cannot enumerate unknown provider
scopes safely. `--rollback --approved` restores original IDs only when the
original provider content and imported version/hash still match. Downgrading
revision 0031 refuses to drop nonempty native tables.

## Durable history and lifecycle (P1-08)

Each correction creates a new registry version and retains its predecessor as
`corrected` until its retention deadline. The authorized `/versions` endpoint
reads the predecessor chain and returns content, operation, actor, evidence,
reason and time; prompt retrieval uses active versions only. Forget traverses
and tombstones the chain. Audit events remain separate from version content.
Revision 0035 prevents self-links and branching version chains. Version reads
and forget requests resolve the newest successor even when given an older ID.
Expired corrected versions hide content immediately. Tombstone transitions
remove provenance evidence, entity labels and content hashes while provider
deletion is retried.

Revision 0032 adds bounded expiry and purge leases. The ten-minute lifecycle
task claims expired or review-expired rows with `SKIP LOCKED`, removes derived
lookup keys and links, and commits tombstones before remote provider I/O.
Provider failures retry with backoff and appear in purge backlog metrics.
Revision 0033 adds owner- and scope-local canonical entities, aliases and
many-to-many links; unknown person names are kept distinct per memory.
Revision 0034 cascades account deletion through memory content, versions,
entities and audit rows. A registry delete trigger records remote provider IDs
in a retryable purge table before the row disappears. New remote records carry
a provider identity fingerprint, which the worker checks before deletion.
Legacy records without that fingerprint remain queued for operator
reconciliation after account deletion. Pending targets remain visible in the
backlog if the matching provider is unavailable. The hourly native reindex pass handles
up to 100 active, unexpired, consented records with missing embeddings, using
the existing local-only reindexer. Downgrades refuse to discard pending purge
targets or entity links. This design does not assert legal compliance by itself.

## Configuration, indexes and storage audit (P2-03)

`MEMORY_PROVIDER` is the authoritative selector when nonempty; an empty value
preserves the legacy `MEM0_MODE` behavior. No additional provider alias was
introduced. `backend/.env.example` records the validated defaults in `backend/core/config.py`;
the OSS vector-store entry is the local Qdrant example, not a core fallback.
Memory is off by default, writes/audit/extraction,
hybrid search, consolidation and entity extraction are enabled behind the master
gate, extraction has a 20-second deadline and two attempts, provider calls have
10-second/30-second call/init deadlines, hybrid retrieval uses a 4-call
concurrency budget, and the lifecycle/reindex schedules are the fixed ten-minute
and hourly entries in `backend/workers/celery_app.py`. `infra/.env.example`
contains local Compose settings only; its memory profile supplies Qdrant and
does not override memory configuration.

Revisions 0031-0035 already provide the relevant indexes: generated `simple` FTS
GIN, embedding identity/dimension lookup, native registry scope partial index,
entity lookup, candidate lookup, registry management and lifecycle due indexes.
P2-03 adds no migration or index because the EXPLAIN evidence above does not
justify an ANN index. Individual registry indexes remain because management,
lookup, lifecycle and provider paths use different leading columns; removing
them would be speculative. Keep the embedding identity/dimension fields in the
index: stale-model detection filters on them before semantic participation.

Storage audit: `memory_candidate_keys` is read by lexical/identity candidate
search and is therefore live derived data. `native_memory_entities` is written by
native persistence and removed by native deletion, but has no current read path;
`memory_entities`/`memory_entity_aliases`/`memory_entity_links` are maintained by
registry writes, confirmation and lifecycle deletion, also without a current
read query. They are retained as explicit compatibility/audit structures until a
versioned migration and consumer plan exists; P2-03 does not delete persisted
entity data speculatively. No `history.py`, `utils.py`, dependency or broad
refactor was added.

## Provider synchronization

PostgreSQL and an external Mem0 service cannot share a transaction. Current
writes require provider success before the registry is finalized, so a failed
provider write never leaves an authorized memory record. Background extraction
uses an idempotency lease keyed by source message id to prevent duplicate jobs.
A durable outbox is the recommended next step for high-volume deployments; it is
not enabled by default because the current flow is synchronous and bounded.

## Source coverage and release boundaries

Automatic ingestion starts from a completed agent run, a unified assistant turn
after its canonical user message is committed, a messaging reply after successful
AI completion, and published/approved meeting decisions or owner-assigned
commitments. Each adapter uses the existing ID-based queue and resolver; raw
transcript, assistant output, bot output, receipts and tool/webhook content are
not trusted. Meeting transcript versions, source revisions and revoked sources
invalidate unconfirmed proposals. MCP/tool output still has no approved durable
memory contract and stays off. Organization-scoped assistant execution does not
grant organization memory access; the memory contract currently has owner,
agent, run and project boundaries only.

The optional Mem0 SDK is pinned to the locked `mem0ai==2.2.1` release. The
application uses the SDK through its provider adapter and does not copy Mem0
source code. Native mode has no Mem0 runtime dependency. Switching providers
requires the explicit dry-run/checkpoint import described above; feature flag
rollback hides memory but does not reverse a schema migration or restore
purged content. Keep old provider access until import and rollback windows close.

Release checks require the backend migration and isolated PostgreSQL memory
integration jobs, Redis-backed worker checks, and frontend `api:check`. The
memory README records local-only setup, rollout gates and operational signals.
The deterministic memory evaluation measures ranking on fixtures only; it does
not establish live extraction quality, production latency or legal compliance.

## Module boundaries

External modules use `MemoryService` (or the prompt-context/orchestrator
adapters) and never import provider internals or repositories. Memory does not
import API composition. The only cross-module dependency is a lazy import of the
canonical `AiModelGateway` inside extraction and relation classification, which
keeps the memory domain free of provider SDKs and avoids import cycles.
