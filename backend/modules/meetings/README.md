# Meetings and meeting intelligence

Meetings are a passive workflow: the assistant does not participate during
recording. A meeting is created, recorded in persistent audio segments,
transcribed and optionally diarized, finalized into a canonical transcript, and
then analyzed asynchronously.

## Lifecycle

```text
scheduled → recording → finalizing → transcribing → analyzing
          → ready for review → completed
```

Recording, analysis-run and action-execution states are separate. A completed
meeting does not mean its proposed actions have executed.

## Analysis

- `meeting_analysis_runs` stores one durable run per transcript snapshot,
  including status, stage, lease, fencing token and provider provenance.
- `meeting_analysis_chunks` stores resumable chunk extraction output.
- Extraction is policy-aware and token-budgeted. Local-only meetings use a local
  structured-output model or are marked degraded; keyword fallback never
  produces executable tasks.
- Decisions and commitments must cite canonical transcript segment IDs.
  Evidence is reconstructed from stored segments, not model-provided quotes.
- Reconciliation runs chronologically across chunks and preserves rejected,
  superseded and unresolved candidates.
- Participants, assignees and deadlines are resolved after extraction. A
  diarization label alone is not a verified identity.

## Actions

Proposals are approval-first. Approval binds the current revision, canonical
parameters and parameter hash. Editing increments the revision and invalidates
approval. Approval requires a reviewed resolution and evidence from the exact
canonical transcript revision. Approval expires after 24 hours. Declined
proposals cannot execute. Execution uses the shared
`TypedToolRegistry` and `PostgresExecutionLedger`; stable logical action keys
prevent reanalysis from duplicating an already approved or executed commitment.
The batch request key binds the actor, tenant, selected actions and revisions;
retries return the recorded result. Partial failures are reported per action.
External writes remain disabled until outbound reconciliation exists.

## Reference

See `backend/modules/ai/README.md` for the unified assistant, processing policy,
tool registry, approvals and durable execution details.

## Phase 4 extraction and reconciliation verification

Phase 4 hardening was implemented against the working tree based on `main` at
`484bcf2`. Existing extraction, speech, model gateway, worker persistence and
meeting services were retained. No meeting analysis request exposes application
tools. Recording remains passive; analysis produces historical evidence and
review proposals.

Changes made:

- `chunking.py` subdivides oversized segments by bounded text spans, including
  unspaced languages. Substrings preserve exact original text, canonical segment
  IDs, timestamps, speakers and character offsets. No words or trailing text are
  silently dropped.
- `core/tokenization.py` now owns the existing offline generation-token counter,
  shared with RAG. Known OpenAI models use verified cached tokenizer assets;
  unavailable/unknown tokenizers use a UTF-8 byte upper bound. No tokenizer
  download or new dependency was introduced. Extraction plans reserve space for
  system instructions, schema and formatting, and validate serialized requests
  plus output allowance against the selected model context window. Reconciliation
  uses the same counter and input budget. Configured routing cost filters and
  existing provider reliability/concurrency controls remain in force.
- `analysis_contracts.py` rejects unknown fields, retains bounded outputs and adds
  first-person commitment provenance and explicit supersession references.
  Prompt version increased to 2. Cached extraction evidence is revalidated;
  unsupported speaker attributions and invented assignee/deadline mentions fail
  validation. Mention text remains historical transcript text, not model-invented
  application IDs or normalized dates.
- `reconciliation.py` handles conflicting statuses conservatively instead of
  reviving rejected decisions by chronology. Explicit candidate references are
  rewritten after deduplication. `relationships.py` applies supersession links
  and handles cyclic relationships conservatively. Commitments linked to
  rejected, superseded or unresolved decisions become uncertain.
- Reconciliation receives canonical evidence excerpts and instructions to verify
  entailment independently of initial extraction. Returned evidence and speaker
  references are revalidated. Omitted candidates remain review-only history;
  rejected/cancelled/superseded statuses are preserved. Failed reconciliation
  downgrades confirmed decisions and eligible commitments instead of leaving
  them actionable.
- `reduction.py` reduces adjacent chunk analyses chronologically before applying
  aggregate output bounds, replacing the former 8,000-character summary slice.
  Each round reduces the number of parts. Reconciliation detects lack of progress
  rather than recursively repeating identical input. Oversized requests or
  outputs fail explicitly; there is no silent evidence/summary truncation.
- `action_resolution.py`, the meeting service and worker use the meeting's local
  calendar date. Ambiguous “next Friday” remains unresolved. A speaker label
  alone cannot assign a task: speaker-based resolution requires explicit
  first-person provenance. Named assignees still require an authorized stored
  participant mapping. Suggested commitments remain marked for review.
- Analysis metadata retains full structured candidate relationships alongside
  topics, risks and unresolved commitments. `test_decisions.py` uses an explicit
  absent-recording fixture instead of unintended nested asynchronous mocks.

Verified results:

- 56 meeting, security, deterministic evaluation, meeting-tool and speech-trigger
  tests passed. Regressions reproduced before fixes for unspaced text, false
  speaker attribution, invented mentions, decision revival, speaker assignment,
  ambiguous weekdays, invented reconciliation evidence, nonterminating reduction
  and commitments linked to superseded decisions.
- 68 RAG unit tests passed after extracting the shared tokenizer helper.
- `test_claim_fencing_and_chunk_resume` passed against disposable PostgreSQL 18
  with pgvector, migrated to existing head `0024`; the temporary cluster was
  stopped afterward. This verifies claim fencing/chunk persistence, not a live
  audio-to-model pipeline.
- Four deterministic meeting fixtures report 1.0 decision-status accuracy,
  action-eligibility accuracy, evidence validity and deadline-review accuracy.
  These are fixture contracts, not live LLM quality measurements.
- File-scoped Ruff lint/format, all four import contracts and diff whitespace
  checks passed. The architecture checker still reports unchanged violations in
  `modules/messaging/router.py` at lines 9, 358 and 383. Test runs emit 17
  LangSmith deprecation warnings.

No dependency, migration, OpenAPI or frontend changes were required. Existing
`MEETINGS_ENABLED`, `MEETING_ANALYSIS_ENABLED` and `MEETING_ANALYSIS_AUTO_START`
remain rollout/disable controls. Fresh analysis keys include prompt version 2;
regenerate older analyses to obtain first-person and supersession provenance.
Optional extra files separate chronological reduction, graph relationships and
shared token counting from orchestration rather than duplicating services.

Production limits remain explicit. Unknown-model token counting is conservative
and may reject an input within a small configured budget. A model unable to
preserve all required candidates within output bounds produces an unavailable
analysis rather than truncated results. Intermediate extraction chunks are
persisted by existing jobs; Phase 5 below adds exact model-request checkpoints
for hierarchical reduction and reconciliation. Exhaustive deployment recovery
validation remains necessary. No durable per-tenant spend-reservation system
was added. Live multilingual model quality, semantic entailment reliability and
browser evidence review were not evaluated. Approval and execution safeguards
remain required; this phase enables no automatic tool writes.


## Phase 5 asynchronous processing verification

Phase 5 extends the existing Celery dispatch, durable analysis runs, chunk
records and transactional outbox. The legacy analyze endpoint already queues
work and returns run identity/status while retaining previous results; no second
analysis endpoint or inline inference path was added. Eager development mode
already uses bounded background threads and remains explicitly non-durable
process execution backed by durable database run state.

Changes made:

- `repository.py` now rejects expired leases for renewal, progress, checkpoints
  and completion. Late worker failures cannot replace cancelled/completed state.
  Extraction writes enforce fencing themselves. Missing legacy leases are
  recoverable, attempt limits apply at admission, and exhausted recovered runs
  become terminal rather than remaining permanently queued for recovery.
- `leases.py` renews leases in short independent transactions. Loss of ownership
  or renewal availability cancels in-flight analysis. Extraction cancels sibling
  tasks when one fails, avoiding orphan model calls and checkpoint writers.
- Admission uses a short PostgreSQL advisory transaction lock and counts active
  durable leases globally and per organization/personal tenant. New settings are
  `MEETING_ANALYSIS_MAX_ACTIVE_RUNS=8` and
  `MEETING_ANALYSIS_MAX_ACTIVE_RUNS_PER_TENANT=2`; these limit concurrent jobs,
  separately from chunk/provider concurrency. No admission lock spans inference.
- `job_context.py` rechecks authenticated owner scope, organization membership,
  project access, feature gates, finalized recording mode/status and strictest
  processing policy. Checks run before inference and each cached/new model
  request, and again before publication. Transcript ID, revision and digest are
  checked before publishing. Cached chunks require exact input digest, model,
  provider, prompt version and policy; ordinal position alone is insufficient.
- `checkpoints.py` records exact successful structured model requests/results,
  including extraction, hierarchical reduction and reconciliation. Random request
  IDs are excluded from matching; semantic inputs, selected provider/model,
  policy and prompt version are included. A restarted gateway reuses matching
  results after rechecking authorization. Invalid structured outputs are not
  stored as successful checkpoints.
- `jobs.py` detaches ORM snapshots before releasing read transactions, preventing
  expired-object access during inference. Progress counts only matching completed
  chunks. Transient errors retry within the existing attempt budget; permission,
  schema/evidence, obsolete prompt and other permanent failures terminate with
  sanitized user-facing errors.
- Reanalysis creation and publication use the same meeting-first lock order.
  Forced reanalysis cancels all prior active runs. Publication checks the newest
  run and locks its fenced state before domain changes, then commits analysis,
  run completion and a minutes-indexing outbox event together. Previous successful
  minutes remain visible if the new attempt fails. Executed action history is
  retained by existing domain publication behavior.
- `indexing_jobs.py` consumes `meetings.analysis.published.v1` through the existing
  event registry. Events contain only run identity. Indexing reloads the published
  snapshot, skips deleted/superseded transcripts/runs and revalidates current
  privacy policy, making post-publication dispatch recoverable after a crash.
- Transcript events recheck current recording mode and completion and reject
  stale transcript identities. A stop/finalize race remains retryable in the
  outbox instead of consuming the event early. Ordinary assistant voice does
  not create a meeting analysis run.

Schema and deployment:

Additive migration `0025_meeting_analysis_checkpoints.py` follows existing head
`0024` and adds non-null `meeting_analysis_runs.checkpoint_json` with an empty
JSON default for old rows/writers. Existing migrations were preserved. No new
HTTP/OpenAPI schema, dependency or frontend artifacts changed. Apply `0025`
before starting the new workers. Existing Celery meeting-analysis routing,
periodic recovery and outbox dispatch remain required for production recovery;
eager mode is a development convenience, not a substitute for Celery/beat.

To disable new analysis, use `MEETING_ANALYSIS_ENABLED` and
`MEETING_ANALYSIS_AUTO_START`; `MEETINGS_ENABLED` and `AI_ENABLED` remain enforced
by workers. Application rollback can leave the additive column in place. If a
schema downgrade is required, stop affected workers first: downgrading to `0024`
drops model checkpoints, so later retries may repeat inference. Meeting records,
analysis runs and previously published minutes survive that downgrade. No live
schema, deployment or infrastructure changes were performed here.

Validation executed against the working tree based on `main` / `484bcf2`:

- 63 targeted meeting, security, deterministic evaluation, speech-trigger and
  route-registration tests passed. Regressions cover exact-request restart reuse,
  authorization before cached reuse, lease-loss cancellation, stale chunk input,
  permanent/transient failure classification, chat-mode event rejection,
  organization revocation and stop/finalize races.
- 11 PostgreSQL cases passed on disposable PostgreSQL 18/pgvector databases,
  migrated to `0025`. They cover fencing/resume, expired leases, late cancellation
  failures, atomic checkpoint key merging, concurrent global/tenant admission,
  migration downgrade/upgrade preservation and the actual asynchronous worker
  entry point with a scripted model boundary.
- Worker tests inject a publication timeout: previous minutes survive, the run
  retries, both extraction/reconciliation are reused without more model calls,
  and one durable indexing event is committed with the successful publication.
  Stricter policy, disabled AI and changed transcript digest prevent publication.
- File-scoped Ruff lint/format, all four import contracts and diff whitespace
  checks passed. The architecture checker still reports unchanged messaging
  router violations at lines 9, 358 and 383. Test runs emit 17 LangSmith
  deprecation warnings. The temporary PostgreSQL cluster was stopped.

These tests exercise transactions and the worker entry point directly. A live
Celery broker/beat restart, external transcription/indexing provider outage,
production load limits and browser polling were not exercised. Durable job
admission is not monetary spend reservation; the Phase 4 tenant-spend limitation
remains. Live model accuracy and the earlier action-execution release limits
remain separate. No commits, pushes or deployments were performed.
