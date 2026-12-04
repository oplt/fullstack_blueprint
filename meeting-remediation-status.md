# AI Assistant & Meeting Remediation Status

Audit head: `0ec6848a3cabfb4461a216b7ad82cc158d2249bc` plus current uncommitted work.
No commits were created. No live provider/model calls or load benchmarks were run.

## Status matrix

### Assistant P0

| ID | Status | Evidence / changed files | Tests |
| --- | --- | --- | --- |
| A01 | Fixed | `ai/assistant_context.py` validates document IDs and rejects project selection in organization scope; `speech/tools.py` rejects model-supplied org mismatch; `rag/tools.py` resolves authorized document IDs before retrieval; `meetings/tools.py` applies resource + recording + org policy before disclosure. | `tests/unit/ai/test_assistant_context.py`, `test_assistant_tools.py`, `test_rag_tool.py`, `test_meeting_tools.py` |
| A02 | Partial | Durable `ai_turn_requests` admission, migration `0043`, duplicate completion replay, request-hash mismatch 409 and duplicate in-flight rejection in `ai/stream_routes.py` + `ai/streaming.py`. A resumable token for an already-running duplicate turn is not exposed. | assistant suite; no dedicated PostgreSQL concurrent duplicate test added |
| A03 | Fixed | `agents/contracts.py` canonical validated hash includes organization; `agents/runtime.py` validates before cache/execute; migration-free. | `test_assistant_tools.py`, `tests/unit/agents` |
| A04 | Partial | `ai/approval_service.py` no longer marks cancelled coverage as failed and reconciles an exact completed ledger receipt before failure. No durable startup resumer/lease recovery for executing approvals. | `tests/unit/ai/test_approval_service.py`, approval-claim integration suite |
| A05 | Fixed | Meeting egress policy gate in `meetings/tools.py`; RAG org/personal document scoping in `rag/tools.py`. | `test_meeting_tools.py`, `test_rag_tool.py` |
| A06 | Already present / verified | Privileged system instructions remain separate; reference/tool evidence is JSON-wrapped USER-role data; no model-created approval authority. | `test_assistant_prompt.py` |
| A07 | Not completed | Provider selection still occurs before all policy/context resolution in `stream_routes.py`. | — |
| A08 | Fixed | `ASSISTANT_MAX_TOOLS` bounded prompt-scored catalog in `ai/assistant.py`; MCP budget reduced accordingly. | assistant unit suite |
| A09 | Partial | `tool_call_id`, attempt, `tool.pending_approval` events; frontend uses call IDs. Native final-answer streaming and reconnect rehydration remain absent. | agent progress tests; frontend AI tests |
| A10 | Partial | Allowed citation fields now include transcript/segment/time metadata. Meeting and speech tools do not yet emit normalized sources on every path. | AI/frontend tests |
| A11 | Not completed | Normal turns still do not use a unified policy-governed memory recall path. | — |
| A12 | Not completed | Read execution still uses the durable execution ledger path; no read/write transaction split. | — |
| A13 | Partial | Approval response envelope has run/status/sources/receipts/revision/error fields. Pending approvals still lack a server reload query in the UI. | approval unit tests |
| A14 | Partial | Unexpected tool/domain errors checkpoint a sanitized terminal state; tool result output bounded to 16k chars. Recoverable read-error taxonomy and pre-call token/cost gates remain incomplete. | agent runtime tests |

### Meeting P0/P1

| ID | Status | Evidence / changed files | Tests |
| --- | --- | --- | --- |
| M01 | Fixed | `meetings/service.py` binds recovery ledger to exact workflow, verifies actor/tenant, treats recent missing-workflow as in-progress, preserves active workflows instead of failing. | `test_decisions.py`, meeting integration suite |
| M02 | Fixed (edit revision optional if omitted) | `repository.claim_action` CAS on revision/hash/approver/expiry; approve/decline/execute require revisions; expired approvals rejected; edit supports expected revision. | `test_decisions.py`, action execution integration suite |
| M03 | Fixed / conservative | Commitment identity disambiguates same-segment tasks, preserves declined/executed commitments, invalidates changed approvals and records unresolved follow-ups. | `test_reanalysis_idempotency.py` |
| M04 | Partial | Recording mode/unique attachment validation, start/stop row locks and state guards, no-recording stop rejection. No full finalizing state or abort/reset endpoint. | meeting unit/integration suites |
| M05 | Partial | Canonical transcript text is returned; free-text edits are separate `note_text`. Segment-level edit enforcement is not implemented. | meeting suites |
| M06 | Not completed | Incremental durable recording upload/recovery not implemented. | — |
| M07 | Not changed / verified | Router analysis entrypoint queues a durable run; direct service path remains for internal/test use. | existing meeting job tests |
| M08 | Not completed | No semantic entailment/accuracy evaluation. | — |
| M09 | Fixed | Server-side scoped meeting search with finalized-status defaults, project/status filters, pagination and deterministic ordering. | `test_meeting_tools.py` |
| M10 | Not completed | Index version invalidation/cleanup not implemented. | — |
| M11 | Not completed | Action union not expanded. | — |
| M12 | Partial | `MeetingDetail.unresolved_commitments` exposes unresolved review state. Typed per-action bulk errors and full review UI states remain incomplete. | meeting suites |

### Cross-cutting

| ID | Status | Evidence |
| --- | --- | --- |
| Q01 | Partial | Added `tests/evaluations/assistant/live_harness.py` and synthetic metric test. No live model/provider run, so no accuracy claim. |
| Q02 | Partial | Added bounded `AI_STREAM_QUEUE_MAX_EVENTS` (256); existing tool-result/tool-count/context bounds retained. No load benchmark or new p95/cost claims. |
| Q03 | Deferred | Optional live transcript, messaging tool adapter and automation not enabled. |

## Migrations and configuration

- `0043_ai_turn_admission.py`: durable assistant turn admission table.
- `ASSISTANT_MAX_TOOLS` (default 16, max 64).
- `AI_STREAM_QUEUE_MAX_EVENTS` (default 256).
- Messaging migrations `0037`–`0042` remain additive from earlier remediation.
- No destructive resets or history rewrites. Existing pending approvals whose hash identity changed are expected to require re-proposal; no silent migration of unsafe approval authority.

## Validation observed

```text
alembic heads -> 0043 (head)
migration backfill tests -> 2 passed
backend focused suites:
  tests/unit/ai tests/unit/agents tests/unit/meetings tests/unit/speech
  tests/integration/agents tests/integration/meetings
  tests/security/ai tests/security/meetings tests/security/tenant_isolation
  tests/evaluations/assistant tests/evaluations/meetings
-> 362 passed, 3 failed (pre-existing unrelated:
   memory service API/test drift in tests/security/tenant_isolation/test_memory.py,
   async test missing pytest-asyncio marker in test_speech_regressions.py)
frontend:
  npm run typecheck -> passed
  npm test -- --run -> 389 passed
  npm run design:check -> passed
  npm run build -> passed
```

`alembic check` still reports pre-existing `memory_registry` default drift; no AI/meeting/messaging schema drift was reported in the migration comparison used during this work.

## Releasability

Writes remain approval-gated and default-safe. This work is not a claim of complete production readiness: A02/A04/A07/A09–A14 and M04–M08/M10–M11 retain the gaps listed above. Live provider evaluation, load/scale testing, browser E2E and optional capability gates were not run and must be completed before enabling those capabilities.
