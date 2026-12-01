# AI and agents

Enable `AI_ENABLED=true` and enable AI in the platform module configuration. This module provides prompt templates and versions, generation runs, provider metadata, usage, reviews, and evaluations. Agents run one turn at a time and persist the run and trace.

The local heuristic provider supports development without credentials. Configure a production model and provider explicitly. Optional RAG and memory context enter generation through `PromptContextService`. The RAG module owns document storage, parsing, indexing, and retrieval. With RAG enabled, the AI document routes delegate to it through the compatibility service.

Phase 06 adds a bounded `AgentRuntime` and `TypedToolRegistry`. Tool definitions
declare schemas, permissions, tenant scope, side-effect class, timeout/retry,
idempotency, approval, and audit policy. Authorization is checked immediately
before execution; model-provided tool names never grant access. Agent workflow
definitions and checkpoints are user/tenant scoped and resumable through the
`/agent/workflow-runs` endpoints. Sensitive tools pause for an approval bound to
the immutable parameter hash, tenant, workflow, and expiration.

MCP is optional and deny-by-default. Configure `AI_MCP_ENABLED`,
`AI_MCP_SERVERS_JSON`, and host/tool allowlists before using the SDK adapter.
Supported MCP behavior, credential-key setup, consent upgrades, and current
limitations are documented in [the MCP module guide](../mcp/README.md).
Administrative, database, filesystem, shell, and unrestricted execution tools
are filtered, tenant credentials are resolved at call time, and external tool
metadata/results are marked untrusted. The default database workflow backend
does not require Temporal; install the `durable` extra only when deploying the
optional Temporal adapter. Celery remains the default for ordinary background
jobs.

## Unified application assistant

`POST /ai/stream` is one canonical command path for text and speech. The
frontend submits a prompt plus authorized context; it never selects chat,
documents, agents or MCP as a mode. `AssistantOrchestrator` discovers
settings- and permission-filtered tools (native modules, `rag.search`, and
approved read-only MCP tools), selects a provider/model through
`AiModelGateway`, and runs the existing bounded `AgentRuntime`. Tool selection
is native model tool calling; there is no keyword classifier or extra
classification request.

Tool adapters call their domain services and inherit domain authorization.
`rag.search` returns bounded evidence with document provenance and never
synthesizes content. Write tools keep `ApprovalRequirement.ALWAYS`: the runtime
pauses with an `approval.required` event, the assistant persists the run,
checkpoint and `AiToolApproval` row, and `POST
/ai/runs/{run_id}/approvals/{approval_id}` revalidates permissions, tenant,
expiry and the immutable action hash before resuming. Rejecting an approval
cancels the run without executing the action.

Clients send input plus authorized context and never select an assistant mode.
`source` records whether the input arrived as text or transcribed voice; both
share the same `/ai/stream` execution path. Voice sources are validated
provenance, not a separate pipeline. `retrieval_mode=required` remains an
explicit context control for dedicated clients that attach documents; automatic
document questions use the model-selected `rag.search` tool instead. An optional
`mcp_connection_id` narrows MCP discovery and still fails closed when MCP or
external-tool policy is disabled. Client-supplied system prompts and manual
intent/MCP mode fields are rejected, and there is no `mcp:` prompt prefix.
Context from documents, transcripts, projects and tools is labelled as
JSON-encoded untrusted reference messages before the conversation. The system
message contains only application policy; reference data never receives system
privileges. This separation complements server-side authorization and approval
controls; it does not make model behavior immune to prompt injection.

The deprecated `needs_tools()`, `explicit_mcp_mode()`, `run_read_tool_turn()`
and read-tool keyword helpers were removed once the frontend and MCP tests
migrated to the unified pipeline.

## Execution scope and durable writes

Every interactive run resolves an `AssistantExecutionScope` from the
authenticated user, the optional active organization header and current
membership. The personal tenant remains the user id; an organization is carried
separately so conversations, checkpoints and approvals keep one isolation model.
Organization membership, module feature flags and the strictest applicable
processing policy are revalidated when a run starts and again when an approval is
resumed.

Assistant tool execution uses `PostgresExecutionLedger`. It claims an
idempotency key with a unique row before the handler runs, binds that row's
transaction to mutating native handlers through `ToolExecutionContext.db`, and
commits the domain change together with the completed execution record and
sanitized audit row. Concurrent replay returns the completed result or fails
closed; read tools keep revalidating current resource access instead of replaying
cached data. External writes stay disabled because outbound dispatch and outcome
reconciliation are not implemented.

Approvals are bound to the workflow, tenant, tool revision and immutable
parameter hash. Decisions transition `pending → approved → executing →
completed|failed` (or `rejected`/`expired`). Resumption rechecks organization
membership, feature availability, provider processing policy, actor/tenant and
the pending tool call before execution. A second decision on an already claimed
approval returns `409`. A crash after claiming leaves the approval `executing`
and the workflow resumable only by an operator; replay never executes the tool a
second time.

## Tool catalog and dynamic evidence

The production registry now composes module-owned adapters and never exposes the
diagnostic `core.echo`/`core.join` tools:

- `rag.search` plus the existing projects, tasks and speech readers.
- `meetings.search`, `meetings.get_summary`, `meetings.get_decisions` and
  `meetings.get_actions` (read-only, meeting-intelligence enabled).
- `notes.search`, `notes.get`, `notes.create` and `notes.update`; writes require
  approval.
- `calendar.list_events`, `calendar.check_availability` and
  `calendar.create_event`; creation requires approval.

Registration is skipped when the owning module flag is disabled, and discovery
rechecks the same flags. Writes remain approval-first and use the durable ledger;
notes and calendar writes join the ledger transaction like project writes.

`AgentRuntime` emits sanitized `tool.started`, `tool.completed` and `tool.failed`
progress events plus `sources.updated` when a tool result includes normalized
citation metadata. The SSE transport merges those citations with prefetched
sources, preserves retrieval degradation flags, and persists the merged sources
with the assistant message. Tool arguments, raw output and provider errors are
never streamed. A failed or unavailable retrieval returns a degraded
`rag.search` result that distinguishes failure from a valid no-match answer.

Deferred by design: `calendar.update_event` (no calendar update service),
`messaging.send` (no provider-neutral send path with replay-safe external
reconciliation) and P2 semantic tool discovery. These operations are not
advertised to the model while unsupported.

## Meeting analysis pipeline

Meeting analysis is now a passive, structured pipeline rather than a keyword
fallback:

- Transcript segments are token-budgeted and chunked with speaker identity,
  timestamps and canonical segment IDs. Oversized segments are subdivided
  without losing their evidence identity.
- Every chunk is extracted with the structured-output model under the active
  processing policy. Under `local_only` the selector chooses a local
  structured-output model; if none exists the analysis is marked degraded
  instead of generating keyword tasks.
- Every decision and commitment must cite canonical transcript segment IDs.
  Invalid evidence fails extraction and can be retried; reconstructed evidence
  is stored from canonical segments, never from model-provided quotes.
- Chunks are reconciled chronologically. Deterministic reconciliation merges
  duplicates and preserves the latest status; an optional LLM reconciliation
  pass refines cross-chunk supersessions, rejections and contradictions, with
  evidence-aware batching when the candidate set exceeds the context budget.
- Participants, assignees and deadlines are resolved after extraction.
  Diarization labels are not identities: only participants with an authorized
  project/organization user mapping can be assigned. Relative deadlines use the
  meeting date, not worker time. Ambiguous identities and deadlines remain
  unresolved and require review.
- Rejected, cancelled and uncertain commitments do not become executable task
  proposals. Suggested and accepted commitments become approval-required
  proposals. A failed analysis leaves the previous successful summary,
  decisions and actions visible and records `analysis_status=degraded`.

## Asynchronous meeting analysis

Analysis no longer runs inside the HTTP request:

- `POST /meetings/{id}/analysis` creates or reuses a durable
  `meeting_analysis_runs` row and returns `202` with the run ID and status.
- `POST /meetings/{id}/analyze` remains for compatibility; it queues the same
  run and returns the previous visible analysis plus `analysis_run_id` and
  `analysis_status`.
- `GET /meetings/{id}/analysis`, `GET /meetings/{id}/analysis/{run_id}` and
  `POST /meetings/{id}/analysis/retry` expose tenant-scoped status and forced
  reanalysis. `POST /meetings/{id}/analysis/{run_id}/cancel` cancels queued or
  running work.
- Transcription completion for recording mode `meeting` writes a durable outbox
  event (`speech.transcript.finalized.v1`). The outbox handler creates or
  retrieves one analysis run per transcript snapshot and dispatches it to the
  `meeting-analysis` Celery queue. Repeated events do not duplicate work.
- `meeting_analysis_chunks` stores each completed chunk output. A retried or
  restarted worker reuses completed chunks and continues from the remaining
  chunks.
- Runs use lease renewal, attempts and a monotonically increasing fencing token.
  A stale worker can no longer save progress or publish results. Publication
  rechecks the run token, transcript ID/version/digest, meeting ownership and
  current processing policy before replacing the visible analysis atomically.
- The transcript index is refreshed when a corrected transcript version is
  analyzed; the superseded meeting transcript document is retired before the new
  version is indexed under the same ACL and processing policy.
- `recover_meeting_analysis_jobs_task` re-enqueues queued, retryable and
  lease-expired runs. `MEETING_ANALYSIS_AUTO_START`, `MEETING_ANALYSIS_ENABLED`,
  lease and retry limits are configurable.

Deployment note: run a Celery worker consuming `CELERY_MEETING_ANALYSIS_QUEUE`.
The transactional outbox publisher must also be scheduled (already part of the
default beat schedule). Without workers, analysis runs remain queued and are
recovered later; the HTTP request never performs unbounded analysis.

## Meeting action execution

Meeting action execution now uses the same durable governance layer as the
assistant:

- `MeetingActionProposal` carries a stable logical `action_key`, revision,
  canonical `parameters_json`, revision-bound `parameters_hash`, approver and
  resolution status. A changed title alone does not create a new logical action.
- `POST /meetings/{id}/actions/approve` validates parameters against the
  registered tool input schema and binds the approval to the exact revision and
  parameter hash. Actions missing an authorized project target are not approved.
- `PATCH /meetings/{id}/actions/{action_id}` edits a proposal, increments the
  revision, clears the approver and invalidates the previous approval.
- `POST /meetings/{id}/actions/execute` claims each approved proposal atomically,
  creates a durable workflow and approval record, and executes through
  `projects.create`, `projects.create_task`, `projects.update_task`,
  `projects.move_task`, `notes.create` or `calendar.create_event` as supported.
- Each attempt has a content-bound execution key covering meeting, logical
  action, revision, tool version, parameters, tenant and actor. The
  `PostgresExecutionLedger` performs the domain mutation and writes the durable
  execution record atomically.
- Replaying the same approved revision returns the recorded result; an already
  executed proposal is skipped and an uncertain `executing` proposal is only
  recovered from a completed ledger record. Stale hashes, revoked approvers and
  concurrent claims fail closed.
- External messaging writes remain disabled because outbound reconciliation is
  not implemented.

## Hardening and evaluation

Recording start now requires an explicit consent acknowledgement. The service
persists the actor and timestamp in meeting metadata before creating or
reopening the recording.

Meeting transcript and minutes indexing is separately gated by
`MEETING_INDEX_TRANSCRIPTS`, which defaults on but can be disabled without
affecting recording or analysis.

Deterministic evaluation suites live under `backend/tests/evaluations/`:

- Assistant capability contracts verify registry availability, approval policy
  and destructive-operation exclusion.
- Meeting fixtures verify decision reconciliation, action eligibility, evidence
  validity and ambiguous-deadline review.

These suites run offline and do not measure live model accuracy. Release
accuracy targets require configured providers and representative labeled
datasets; provider-independent authorization, evidence, idempotency and tenant
controls remain enforced regardless of model output.







Use `backend/.venv/bin/python -m pytest backend/tests/unit/ai backend/tests/unit/agents backend/tests/security/ai`
from the repository root.

## Phase 1 consolidation verification

Phase 1 implementation has been checked against the working tree based on
`main` at `484bcf2`. Existing unified orchestration, automatic native tool
selection, approval gates, editable voice drafts, provenance, recovery,
bounded history, cancellation and `/ai/stream` transport were retained.
AI-06 is verified: legacy keyword/manual MCP helpers have no active callers;
capabilities advertise only `auto`, and the assistant has no semantic selector.

The remaining corrections separate reference context from system policy in
both interactive and JSON responses and classify plural-only voice provenance
as voice input. Request/response schemas and migrations are unchanged. Existing
user changes, including later-phase work, remain in place.

Verification performed for this phase:

- 89 targeted backend tests passed across assistant contracts, orchestration,
  scope, processing policy, MCP authorization, prompt injection and stream routes.
- 41 assistant workspace tests passed, including transport, composer and recovery.
- Seven deterministic capability cases passed: contract coverage 100%, write
  approval coverage 100%, destructive-operation exclusion verified. These are
  contract checks, not measurements of model reasoning or tool-selection accuracy.
- A scripted provider verifies direct answers require no tool execution and a
  mixed request feeds both actual tool results back into the existing runtime.
- Reference-role regressions cover text/voice input and text/JSON output; all
  four fail when reference context is returned to system policy. The plural
  voice transport regression also failed before its fix.
- File-scoped Ruff lint/format and ESLint passed. The frontend design checker
  passed with zero warnings. Backend tests emitted 17 existing LangSmith
  `asyncio.iscoroutinefunction` deprecation warnings.

No live local/cloud provider evaluation or browser end-to-end session was run.
The built-in `local` provider is deterministic and does not support native tool
calling; it is not a local LLM. A model without registered tool support receives
no tool schemas and instructions to disclose unavailable operations. Cloud and
compatible-provider adapters support native tool messages, subject to configured
model capabilities and processing policy; live provider behavior still requires
validation with the deployment's permitted models.

No deployment, dependency, migration or feature-flag changes are required by
these corrections. Existing `AI_ENABLED` and module flags remain the disable
controls. Phase 2 durability/concurrency release gates are separate; these
Phase 1 results do not establish production readiness for autonomous writes.

## Phase 2 authorization and durable execution verification

Phase 2 hardening retains the existing personal-tenant/organization isolation
model and existing execution tables. AI-01 is addressed through explicit scope
resolution rather than replacing the personal tenant with an organization id.
AI-02 is verified: both initial interactive execution and approval resumption
supply the durable PostgreSQL ledger and audit sink to the orchestrator.

Corrections made in this phase:

- `assistant_context.py` revalidates selected project access, including approval
  resumption. Domain handlers continue to enforce target-specific read/write roles.
- `approval_service.py` checks the pending approval's tenant and run plus the
  checkpoint's run and organization. Resumed checkpoints retain project scope.
  Resumption copies the original state so completed-action detection remains
  correct when another approval or a later failure follows a successful action.
- `repository.py` supports locking execution lookup. `execution_ledger.py` locks
  existing execution rows before retrying failed claims, preventing two workers
  from repeating a previously failed mutation. Unique keys continue to arbitrate
  concurrent first claims. Every ledger lookup enforces workflow ownership.
- Assistant audits retain metadata only, including for a tool requesting `FULL`
  audit policy. Arbitrary tool output can contain credentials or private content
  and is not copied into the audit record. Execution output remains persisted in
  the workflow-bound execution record for durable replay.
- Audit completion is remembered only after successful commit. A failed audit
  insert rolls back both the native domain mutation and execution claim.

Validation executed against the working tree based on `main` / `484bcf2`:

- 138 tests passed across `tests/unit/agents`, assistant scope/approval/tools/
  consolidation, `tests/security/ai`, and stream-route integration tests.
- Nine PostgreSQL integration cases passed in a disposable local PostgreSQL 18
  cluster with pgvector. Each test database migrated to existing head `0024`.
  Cases cover atomic writes, rollback, concurrent initial claims, concurrent
  failed-claim retries, cancellation and fresh-ledger replay, atomic/sanitized
  audit persistence, concurrent approval consumption and cross-user denial.
  A separate worker process exits with `os._exit` after flushing a domain write:
  the database rolls back its mutation and claim; restart/replay produces one
  logical effect.
- The failed-claim race reproduced two writes before locking was added. Audit
  disclosure, cross-workflow replay, revoked project scope, altered approval
  identity and mutated resumption baseline also reproduced before their fixes.
- File-scoped Ruff lint and formatting passed. All four import-linter contracts
  passed. The architecture checker reports existing violations in
  `modules/messaging/router.py` at lines 9, 358 and 383; that file was unchanged.
- Test runs emit 17 existing LangSmith deprecation warnings. No live model or
  external side-effect test was performed; unsupported external writes remain
  disabled.

To repeat the database proof, point `DATABASE_URL` at a disposable-capable local
PostgreSQL/pgvector instance and run from the repository root:

```sh
backend/.venv/bin/python -m pytest \
  backend/tests/integration/agents/test_execution_ledger_postgres.py \
  backend/tests/integration/agents/test_execution_audit_postgres.py \
  backend/tests/integration/agents/test_assistant_approval_claims.py \
  backend/tests/integration/agents/test_execution_crash_postgres.py -q
```

The shared fixture creates and drops isolated test databases; do not point this
command at a production server. The disposable cluster used here was stopped.
No migrations, dependencies, public schemas, deployment configuration or feature
flags changed. Disable interactive AI through `AI_ENABLED` if rollback is needed.

These tests establish transaction/replay safety for supported native writes.
They do not establish automatic recovery of an approval left `executing` by a
worker crash: duplicate approval decisions still fail closed with 409 and
require reconciliation rather than blind consumption again. Resource-version
preconditions beyond the domain services' existing checks and exhaustive
crash-window/release validation remain necessary before claiming full Phase 2
production readiness. No autonomous or external writes were enabled.

## Phase 3 tool and RAG integration verification

Phase 3 extends the existing module-owned registry, bounded runtime and SSE
contracts. Projects, speech, RAG, meetings, notes and calendar adapters already
existed in this working tree; they were retained. Diagnostic echo/join tools
remain outside the production catalog. AI-07 and AI-14 are verified for the
supported adapters: the runtime emits intermediate tool progress, and module
services own tool execution and authorization.

Corrections and additions:

- `assistant.py` filters discovered native/MCP schemas through the registry's
  existing execution permission/tenant checks using the current scope. This
  prevents exposing write schemas to a read-only execution scope. Existing MCP
  consent, descriptor fingerprints, processing policy and external-write blocks
  remain enforced by the MCP integration and runtime.
- `assistant_context.py`, `agents/contracts.py`, `agents/runtime.py` and
  `stream_routes.py` carry authorized project/document context to each tool.
  Approval checkpoints and resumption preserve these constraints. `rag.search`
  defaults to the authoritative scope, permits narrower document subsets and
  rejects attempts to widen it or switch projects. An explicit empty document
  allow-list returns no matches without invoking retrieval. Retrieval continues
  to use existing owner authorization, project membership and evidence checks;
  `rag/scope.py` needed no duplicate implementation.
- `rag/tools.py` distinguishes degraded empty retrieval from a successful empty
  search. Runtime progress emits source updates even when retrieval fails or
  finds no sources. `assistant_events.py` and the existing SSE adapter carry
  degradation/no-match flags to the existing frontend transport. No retrieved
  tool body, credentials or private reasoning is copied into progress messages.
- Dynamic, sanitized citations are retained in `AgentRunState` and workflow
  checkpoints, alongside explicit attachment citations. Approval completion
  persists them in conversation history instead of losing them after resumption.
  Older checkpoints without the new optional fields still load with defaults.
- Meeting decisions/actions use the existing `DecisionResponse` and
  `ActionProposalResponse` schemas while retaining bounded transcript evidence.
  Resource denial returns sanitized errors.

Validation executed on the working tree based on `main` / `484bcf2`:

- 172 targeted backend tests passed across agent runtime/workflows, assistant
  tools/scope/events/approvals, retrieval degradation/consolidation, AI security,
  stream routes and deterministic assistant capability evaluation. New tests
  cover attachment narrowing, empty scopes, project switching, permissions,
  source checkpoint round-trips, approval persistence and typed meeting evidence.
- Scripted native/MCP sequences share one runtime and call budget; exceeding the
  budget stops before the next tool executes. These tests exercise authorization
  and sequencing without sending remote requests.
- 17 frontend streaming/transport tests passed. No frontend code changes were
  needed because the existing source/degradation event consumer handles the
  corrected backend events.
- File-scoped Ruff lint/format and `git diff --check` passed. All four import
  contracts passed. The architecture checker still reports the unchanged
  messaging-router violations at lines 9, 358 and 383.
- Backend runs emit 17 existing LangSmith deprecation warnings. The seven
  deterministic capability cases pass; this is contract coverage, not live
  model tool-selection accuracy. Live provider/MCP sessions and browser
  end-to-end testing were not performed.

No dependency, migration, OpenAPI schema or deployment changes were needed. Internal tool schemas and checkpoint JSON were extended; no new
HTTP endpoint or competing runtime was introduced. Existing `AI_ENABLED`,
`RAG_ENABLED`, module flags and MCP controls remain the disable mechanisms.

`calendar.update_event` remains unavailable because the calendar domain service
has no supported update operation. `messaging.send` and other external writes
remain disabled until durable dispatch/reconciliation and policy guarantees
exist. No stub tools were registered. Semantic tool discovery/benchmarks remain
P2; the current small catalog uses native tool selection. Phase 2's recorded
production-readiness limits remain applicable; Phase 3 does not enable
additional autonomous writes.
