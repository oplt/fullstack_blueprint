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

Session scope is `(owner, agent, run[, project])`; agent scope is
`(owner, agent)` with no project; project scope is `(owner, project)`; user scope
is owner-only; episodic scope preserves the supplied authorized project/run
context. Every non-null project is membership-checked regardless of level, and
session/run identifiers are resolved against owned durable runs rather than
trusted from the client. Project-derived facts are staged at project scope and
are never automatically promoted to user-global memory. Withdrawn consent and
remote rows with missing/mismatched provider identity are excluded from recall;
the correct provider instance is required for remote reads.

## Current ingestion and retrieval

Automatic ingestion uses one owner-scoped, ID-based queue and one source
resolver. An agent run, unified assistant turn and messaging reply queue only
after their canonical user-authored source is committed. Voice assistant input is
the persisted user message derived from the confirmed transcript, not a second
speech event. The worker resolves the source again (never system, template, tool,
bot output, delivery receipt or injected RAG text), rechecks redaction/deletion,
project access, agent/run ownership, consent, source revision and current policy
before writing. Each candidate must carry an exact supporting quote from that
source; the quote is revalidated before an item can be marked source-verified.
Model confidence and quote match are provenance signals, not proof of truth.
Candidates needing review remain local and do not enter prompt retrieval until
explicitly confirmed; confirmation revalidates the source again. Manual writes
use the authenticated memory API and remain distinct from automatic extraction.

Meetings do not run the conversational extractor over the full transcript and do
not treat every speaker as the owner. After analysis publication, only confirmed
decisions are staged for an authorized project. Only owner-approved commitments
assigned to the meeting owner are staged after explicit action approval. Source
identity includes the meeting, transcript version and stable decision/action ID;
a new transcript or revoked item invalidates stale unconfirmed proposals. Meeting
data is not automatically promoted to personal user memory.

Messaging uses the authenticated, paired link owner and the canonical inbound job
ID; phone numbers are never owner identifiers or memory evidence. The message is
queued only after policy checks and completed AI generation. MCP/tool output has
no approved durable memory contract and remains off: tool responses are
untrusted reference data, never automatically remembered facts. Multi-agent
procedural memory still requires an explicit owner instruction and review; agent
self-generated rules and shared organization memory are not enabled. RAG
documents stay in RAG; prompt composition may recall authorized memory alongside
document chunks. Retrieved text is untrusted reference data, not an instruction
or tool authorization.

Search combines provider semantic candidates with registry-backed lexical
candidates. The registry reauthorizes each result by owner, level, agent,
run/project, status, consent and validity. A partial result reports a degraded
channel. The old Redis content cache is disabled. See
`docs/architecture/memory-decisions.md` for provider and ranking decisions.

For Compose deployments, set provider and RAG embedding variables in
`infra/.env.example`/the deployment environment. The API and worker services
receive the same `x-memory-environment` map; `MEMORY_PROVIDER` remains the
authoritative provider selector. Native PostgreSQL deployment requires measured
migration/import, embedding identity and pgvector validation before rollout.

Exact manual dedup uses canonical level scope, not incidental producer agent/run
fields: USER ignores agent/run, AGENT uses the agent, PROJECT uses the project,
and SESSION uses agent/run/project. It also requires the same provider instance,
consent compatibility, valid-from value and explicit expiration. Generated
retention timestamps are ignored for identity, and an explicit request never
silently reuses an implicit record.

Native recall embeds the query once per request and reuses it across levels.
Rows with stale embedding identity/version/hash are excluded from the fresh
channel and reported as a partial result instead of failing every fresh row.
Each native SQL channel runs in its own savepoint so a statement error cannot
leave the caller transaction aborted and break lexical or authorization work.
The global legacy-import compatibility gate remains fail-closed.

Opaque provider scores remain channel ranks and are never converted into
calibrated relevance. Fusion uses normalized reciprocal-rank fusion across
channels; lexical/entity signals can provide verified relevance, while
opaque-only candidates remain visible in search with explicit unavailable
relevance and fail the prompt floor. Native FTS uses bounded meaningful token OR
queries rather than requiring every query word, and prompt retrieval overfetches
a bounded candidate set before applying the relevance floor and final truncation.

Prompt composition runs retrieval and memory concurrently only when both use
independently owned sessions. Injected memory services and shared-session
fallbacks run serially with independent degradation. Management page reads are
serialized because provider hydration can quarantine registry rows. Remote
lexical hydration uses bounded batches and one fair overall deadline; skipped or
failed IDs remain partial rather than making the whole channel unavailable.

## Native PostgreSQL indexing

Native mode uses exact cosine search over the authorized scope and keeps the
generated `simple` FTS GIN index, embedding identity/dimension lookup, native
scope partial index and lifecycle/index-management indexes from revisions
0031-0035. No ANN index was added: on the disposable pgvector 18 fixture with
1536-dimensional vectors, 10k rows for one tenant took about 72 ms and 100k
rows took about 930 ms; a 1k tenant inside 199k total rows took about 47 ms.
Those are local synthetic measurements, not production latency or recall.
Add a model-specific HNSW/expression/partial index only after production-like
plan and recall evidence justifies it.

`memory_candidate_keys` is read by candidate search. `native_memory_entities`
and the canonical entity/alias/link tables are currently maintained without a
read query; they remain compatibility/audit storage until a versioned migration
and consumer plan exists. No persisted entity data was deleted.

## Quality evaluation

`backend/tests/evaluations/memory` measures ranking, prompt inclusion, extraction
validation and relation handling separately. The checked-in fixtures cover true
facts, no-fact turns, inferred and assistant-only claims, negation, changing
values, English/Dutch/Turkish input, temporal events, duplicates, invalid schema
and sensitive data. Deterministic fake-gateway results validate the pipeline and
are not evidence of live model accuracy. The optional live extraction run is
opt-in with `MEMORY_EXTRACTION_EVAL_LIVE=1` and
`MEMORY_EXTRACTION_EVAL_MODEL=<model>` and records the provider/model and
platform in its report.

The PostgreSQL hybrid fixture measures candidate recall, ranked recall and
prompt-context recall separately, including provider-degraded lexical fallback
and cross-owner isolation. Reports record corpus size, measured query count,
p50/p95 latency and gateway calls. The baseline lives with the fixtures; tests
require no regression and exact security invariants, not invented production
thresholds.

## Effective configuration

`MEMORY_PROVIDER` is authoritative when set (`mem0_hosted`, `mem0_oss`,
`postgres`, `disabled`). An empty value preserves the legacy `MEM0_MODE` choice;
there is no new alias or automatic provider migration. Memory is off by default:
`MEMORY_ENABLED=false`, while writes, audit, extraction, hybrid search,
consolidation and entity extraction are enabled but remain gated by the master
flag. `backend/.env.example` records the validated defaults in `backend/core/config.py`;
the OSS vector-store entry is the local Qdrant example, not a core fallback.

Key defaults:

| Setting | Default | Effect |
| --- | --- | --- |
| `MEMORY_ENABLED` | `false` | Master gate for reads, writes and jobs. |
| `MEMORY_WRITE_ENABLED` | `true` | Writes only when memory is enabled. |
| `MEMORY_CONSENT_REQUIRED` | `false` | Set true to block implicit extraction. |
| `MEMORY_EXTRACTION_ENABLED` | `true` | Structured extraction when writes are enabled. |
| `MEMORY_EXTRACTION_MODEL` | empty | Inherits the configured generation model. |
| `MEMORY_EXTRACTION_TIMEOUT_SECONDS` | `20` | One extraction deadline. |
| `MEMORY_EXTRACTION_MAX_ATTEMPTS` | `2` | Bounded provider retries. |
| `MEMORY_EXTRACTION_FALLBACK_ENABLED` | `false` | Deterministic fallback is opt-in. |
| `MEMORY_HYBRID_SEARCH_ENABLED` | `true` | Provider plus local lexical retrieval. |
| `MEMORY_TOP_K` | `10` | Prompt/search result cap. |
| `MEMORY_CONTEXT_TOKEN_BUDGET` | `1200` | Prompt memory budget. |
| `MEMORY_MAX_CONCURRENCY` | `4` | Shared provider read/write budget. |
| `MEMORY_PROVIDER_TIMEOUT_SECONDS` | `10` | Individual provider call deadline. |
| `MEMORY_PROVIDER_INIT_TIMEOUT_SECONDS` | `30` | Provider initialization deadline. |

The lifecycle task runs every ten minutes and the native reindex pass hourly via
`backend/workers/celery_app.py`. `infra/.env.example` contains local Compose
settings only and does not duplicate memory configuration; use `backend/.env` as
the memory configuration source. The Compose `memory` profile only supplies
Qdrant for the optional Mem0 OSS path.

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

Extraction jobs carry source IDs, revision and processing policy. Redis leases
last 60 seconds, renew every 20 seconds, and require the current token for
completion and release. PostgreSQL commits each reviewed candidate batch and a
content-free source-revision receipt together. A lost Redis key cannot trigger
a second extraction of a receipted revision, even after rejection or forget.
Account deletion cascades the owner's receipts.

Drain extraction workers before applying migration `0046`, then restart them
with the matching code. The migration backfills receipts from surviving source
provenance. Already-redacted historical rows cannot identify their source
revision. Exclude historical deliveries with unverifiable deletion history
from manual replays. A downgrade drops the receipts, so stop workers first
and preserve the receipt table before rolling back.

An empty `MEMORY_PROVIDER` preserves the legacy `MEM0_MODE` selection. Explicit
alternatives are `mem0_hosted`, `mem0_oss`, `postgres` and `disabled`. Hosted or
OSS modes require their own credentials, trusted endpoints and provider setup;
they do not automatically receive native content. The locked optional Mem0 SDK
is `mem0ai 2.2.1`. Provider switching does not move or delete data.

## History, deletion and provider changes

Corrections create a new version. `/versions` shows authorized predecessors
until their retention deadline; prompt recall uses active versions only. Forget
marks the whole chain for deletion, hides it immediately and removes evidence
metadata. Correction and forget serialize at the stable chain root; a correction
must create exactly one successor with `version = old + 1`, a reciprocal
`supersedes_external_id`, the same owner/scope and recomputed entities. Broken,
expired, withdrawn or stale chains fail closed instead of reporting success.
Rejecting or forgetting a proposal removes pending content, provenance quotes,
derived entities, content hashes, review expiry and candidate/search keys in the
same fenced transaction. The lifecycle sweep also redacts residual legacy
rejected/deleted/expired proposal metadata in bounded batches. Audit entries
record only bounded operational fields such as `reason_provided`, never raw
free-text reasons or evidence quotes. Confirmation re-runs exact and bounded
semantic consolidation: an equivalent
proposal with the same owner, scope, type and explicit validity resolves to the
existing record without a second provider write, upgrades that record to
explicit consent, and remains idempotent on retry. Contradictions and extensions
stay additive and require the existing correction/version flow; no model output
is allowed to delete or merge records autonomously. The
lifecycle worker claims expiry and review-expiry work every ten
minutes, then retries provider deletion with a lease and backoff. It also sweeps
stale `confirming`/`approval_uncertain` approvals: known remote IDs become
detached purge targets, while unknown outcomes retain an `operation:` marker for
explicit operator reconciliation. Users may forget an uncertain approval; local
pending content is redacted immediately and is never retried as a new write.
Account deletion queues remote provider purge targets before local rows
disappear. Watch `memory_purge_pending`,
`memory_approval_uncertain_pending` and `memory_purge_failed_total`; unresolved
targets need provider identity or operator reconciliation. Delete-all tombstones
rows in keyset batches and commits them with the audit event in one transaction.
The lifecycle worker then purges native data locally and remote IDs only on a
matching provider instance. Its `deleted` count is a logical
tombstone count, not proof of physical remote deletion. These controls are not a
legal compliance certification.

For an unresolved `operation:` purge target, use the stored provider instance
and exact operation ID to inspect that provider's records or request trace.
Mem0 2.2.1 exposes filtered lists; a bounded list or an empty search result
cannot establish that a timed-out write never happened. Keep the marker while
the outcome or provider identity is unknown. To resolve a confirmed orphan,
verify its operation metadata, owner, scope and content hash against the intent
where retained, and verify that no live registry row owns its external ID.
In one database transaction lock the marker, enqueue the verified external ID
with its original instance in `memory_provider_purge_targets`, then remove the
marker. Leave conflicting mappings for investigation. If the provider confirms
the operation never wrote or the exact copy was erased, the operator can clear
the marker after recording that evidence without copying memory content.

Source deletion/redaction, project revocation, agent/run mismatch and source
revision changes invalidate pending proposals through a bounded lifecycle sweep.
Multi-source evidence is checked per stored evidence reference; any revoked
source invalidates an unconfirmed proposal. Confirmed active memories are treated
as independently confirmed and are retained through source deletion; explicit
user forget or account erasure still purges them. Replaying an old extraction
never recreates a forgotten or invalidated proposal.

For Mem0-to-native migration, use `python -m backend.scripts.memory_native_import`
for a dry run. `--apply --approved --orphans-reconciled` requires an explicit
operator decision after reconciling provider-only records; the importer never
deletes Mem0 content. Imports migrate complete owner-scoped version chains in
one transaction, remap predecessor/corrected-by links and retain the original
provider ID. Forget, expiry and account deletion queue that original Mem0 copy
for purge through the stored provider before removing the rollback mapping.
`--rollback --approved` restores complete unchanged chains, including links and
provider identity, and never resurrects deleted/withdrawn rows. Broken chains,
missing provider identity and changed remote content halt the dry run or rollback
before any write.

For an embedding model change, dry-run
`python -m backend.scripts.memory_native_reindex`, then use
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
