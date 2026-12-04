# MCP change and verification report

## 2026-12-04 P2 gate review

The requested P2 features remain unavailable. P1-08 OAuth, P1-09
multiple/organization accounts, and P1-10 live provider verification are still
open; no GitHub host app is registered for this deployment. The release order in
`mcp.txt` places external writes and mixed workflows after those controls. The
inbound server, resources/prompts and MCP Apps also lack their own authentication,
consent and sandbox contracts. No external write or inbound MCP capability was
enabled in this review.

The focused command
`backend/.venv/bin/python -m pytest -q
backend/tests/unit/agents/test_external_write_gate.py
backend/tests/unit/agents/test_workflow_authorization.py
backend/tests/unit/agents/test_mixed_assistant_tools.py
backend/tests/architecture/test_optional_capability_routes.py
backend/tests/security/ai/test_mcp_authorization.py`
passed: 18 tests and 2 subtests. It verifies the current external-write denial,
workflow/scope restrictions and optional-route behavior; it is not acceptance
proof for P2 implementation. Exact missing controls are listed in the [P2 status
table](mcp-decisions.md#work-remaining-from-the-requested-platform).

## 2026-12-04 P1 checkpoint

Working tree on `4fdf639` (uncommitted changes preserved). P1-05 now maps a
platform 503 during MCP execution to a safe, retryable transient AI error rather
than an invalid request. The regression in
`backend/tests/unit/mcp/test_module.py::test_platform_outage_is_a_transient_mcp_error`
failed before the fix and passed afterward.

Checks executed for this checkpoint:

| Check | Result |
| --- | --- |
| MCP unit module and error tests | 31 passed. |
| MCP TLS, transport and admission tests with default environment | 9 passed, 2 skipped for missing Redis. |
| Admission tests against disposable Redis | 3 passed. |
| Maintenance, catalog bounds and server configuration tests against disposable pgvector PostgreSQL | 8 passed. |
| Four focused frontend MCP test files | 15 passed. |
| `npm run typecheck` | Passed. |
| Ruff lint and format checks on changed Python files | Passed. |

The disposable Redis and PostgreSQL containers were stopped after testing.
GitHub is the selected provider for later OAuth and live interoperability work,
but no host GitHub App or OAuth App is registered yet. P1-08 OAuth and P1-09
multiple/organization accounts remain unavailable. P1-10 has documentation
review only; no authenticated provider session was run. See the [current P1
status](mcp-decisions.md#work-remaining-from-the-requested-platform). This
checkpoint does not establish production readiness or include performance
measurements.

Date: 2026-11-30. This is a correctness/security hardening pass, not completion of
the entire integration platform requested in `mcp.txt`. The detailed remaining
capabilities and prerequisites are in [implementation status](mcp-decisions.md).

## Root causes and corrections

- Connection verification inherited the route's database transaction. Connect
  now releases it before remote verification; tests assert transaction state at
  remote-call boundaries.
- An integration already in SQLAlchemy's identity map could supply old decrypted
  credentials after another session rotated them. Shared credential reads now use
  `populate_existing=True`; a real two-session regression reproduced and fixed it.
- Disconnect deleted the connection required by activity lookup. It now revokes
  credentials, retains connection/audit metadata, clears consent and advances the
  generation. Reconnect reuses the retained connection with fresh consent.
- Complete descriptor hashes were used as tool IDs. Stable name-based IDs now
  have independent descriptor fingerprints and catalog revisions. Descriptor
  changes revoke consent. Agent definitions capture server-reviewed fingerprints;
  execution rejects changed revisions even after another session reapproves them.
- Consent allowed requests without a reviewed generation. The public contract now
  requires it; stale updates fail with 409 and missing revisions with 422.
- MCP mode without a selected connection could enumerate accounts after slicing
  arbitrary prompt text as a server name. Only a genuine legacy prefix is parsed;
  unselected explicit mode is rejected.
- External policy was checked before collecting voice-source confidentiality.
  It is now checked after all source restrictions are combined, before streaming.
- Cached native reads could bypass resource authorization inside the handler.
  Read replay now reruns handlers; external write replay remains disabled.
- A clean frontend consent draft could retain its old generation after refresh.
  Subsequent edits now use the current revision. Revoked chat selections remain
  visible and are blocked from sending without silently switching modes.
- Enabled MCP deployments did not validate catalog/key/SDK configuration at
  startup. Validation now fails before traffic; disabled deployments need no SDK.

Existing rollback snapshots, canonical integration-before-connection locking,
generation compare-and-set operations, three-call approval queue recovery, and
bounded transport protections were retained and verified rather than rewritten.

## Checks actually executed

| Check | Result |
| --- | --- |
| `backend/.venv/bin/python -m pytest backend/tests -q` | 552 passed, 98 skipped, 2 subtests passed. The default test environment uses unreachable service URLs; skips are not claimed as passes. |
| Disposable PostgreSQL: MCP service, lifecycle, concurrency, credential cipher tests | 20 passed, including credential rotation with a stale identity map, revocation during verification/execution, consent/discovery race, cancellation auditing, reconnect, and workflow revision binding. |
| Disposable PostgreSQL fresh-schema model check | Passed separately. |
| Real SDK protocol regression tests | 2 passed, also included in the broad backend run; in-process ASGI server, no provider credentials. |
| Alembic `heads`, `upgrade head`, `current`, `check` | Passed on a new disposable pgvector PostgreSQL database. One head: `0019`; no schema drift. Existing development databases were untouched. |
| Changed Python Ruff lint and formatting | Passed. |
| Backend architecture checker | Passed: 31 route adapters. Actual script is `backend/scripts/check_architecture.py`. |
| Import-linter | 4 contracts kept, 0 broken. |
| `npm test` | 88 files, 331 tests passed. |
| `npm run typecheck` | Passed. |
| API generation and `npm run api:check` | Passed; generated files were produced from backend OpenAPI. |
| ESLint | Direct `node node_modules/eslint/bin/eslint.js .` passed with 0 errors and 19 warnings. The `npm run lint` command wrapper first failed to parse its output; the underlying checker was then executed directly. |
| `npm run design:check` | Passed: 335 source files, 0 warnings. |
| `npm run build` | Passed, including PWA generation. |
| `npm audit --audit-level=high` | 0 vulnerabilities reported. |
| Locked all-extras export and `pip-audit --strict` | No known vulnerabilities found. Explicit `/tmp` caches were needed because the default cache directories are read-only. |
| Trivy vulnerability/secret/misconfiguration scan | **Failed**, exit 1: 9 critical `gcp-service-account` secret-pattern findings in installed Anthropic SDK Python source under `backend/.venv/lib/python3.14/site-packages/anthropic/`. No matched content is reproduced here, and findings were not suppressed. Initial scan also required retry with a writable cache. |

The broad backend run reports upstream LangSmith/MCP deprecations and an
unawaited AsyncMock warning attributed to
`test_meeting_decisions.py::test_analysis_creates_evidence_backed_decisions`.
No unrelated test code was changed to hide these warnings.

Browser/Playwright E2E, live-provider interoperability, distributed admission/load
tests, deployment profile tests, and live model evaluations were not run. OAuth,
multiple/organization accounts, external writes, inbound MCP server, resources,
prompts and mixed-workflow acceptance scenarios remain unimplemented. This pass
does not establish production readiness of that broader platform.

## Files changed by this pass

Paths are relative to the repository root. Existing user changes were preserved,
including concurrent configuration edits; the list covers this pass's edits only.

```text
README.md
backend/api/lifecycle.py
backend/modules/agents/contracts.py
backend/modules/agents/runtime.py
backend/modules/agents/workflow.py
backend/modules/ai/README.md
backend/modules/ai/assistant.py
backend/modules/ai/stream_routes.py
backend/modules/integrations/service.py
backend/modules/mcp/client.py
backend/modules/mcp/registry.py
backend/modules/mcp/repository.py
backend/modules/mcp/router.py
backend/modules/mcp/schemas.py
backend/modules/mcp/service.py
backend/modules/mcp/tools.py
backend/modules/platform/README.md
backend/tests/integration/agents/test_pending_queue.py
backend/tests/unit/ai/test_assistant_tools.py
backend/tests/integration/mcp/test_lifecycle.py
backend/tests/unit/mcp/test_module.py
frontend/src/features/ai/workspace/AiChatWindow.tsx
frontend/src/features/ai/workspace/AiChatWindow.test.tsx
frontend/src/features/ai/workspace/ChatComposer.tsx
frontend/src/features/ai/workspace/ChatComposer.test.tsx
frontend/src/features/ai/workspace/streamChat.ts
frontend/src/features/ai/workspace/streamChat.test.ts
frontend/src/features/integrations/mcp/McpConnectionDetails.tsx
frontend/src/features/integrations/mcp/McpConnectionDetails.test.tsx
frontend/src/features/integrations/mcp/McpConnectionsPanel.tsx
frontend/src/features/integrations/mcp/catalog.ts
frontend/src/lib/generated/openapi.json
frontend/src/lib/generated/types.ts
docs/architecture/core-decisions.md
```

New files:

| Path | Purpose |
| --- | --- |
| `backend/tests/security/ai/test_mcp_authorization.py` | Explicit/legacy routing, retrieval isolation, confidentiality and disabled-feature regressions. |
| `backend/tests/integration/mcp/test_concurrency.py` | Real PostgreSQL sessions and remote-boundary lifecycle races. |
| `backend/tests/contracts/mcp/test_protocol.py` | Working isolated test server and real SDK protocol checks. |
| `backend/modules/mcp/README.md` | Operator configuration, trust boundaries, upgrade steps and troubleshooting. |
| `docs/architecture/mcp-decisions.md` | Ownership tree, safety decisions, and explicit incomplete feature inventory. |
| `docs/architecture/mcp-verification.md` | This requested change/verification report. |

No files were deleted or consolidated. No database migrations or dependency
changes were introduced. Catalog revisions use existing JSON storage; historical
migrations remain unchanged. The disposable test container was created solely
for this pass and removed after verification.

## Upgrade, security and operations

Existing descriptor-derived IDs are not silently migrated into new consent.
Rediscover and reapprove tools, then recreate affected MCP agent definitions.
Old definitions without fingerprint bindings fail closed. Older API clients must
send consent `version`. See the [module guide](../../backend/modules/mcp/README.md)
for production environment variables and credential-key retention/rotation rules.

The security architecture continues to use one credential store, processing-policy
pipeline, typed tool registry, AI gateway and agent runtime. New checks preserve
source confidentiality, authoritative credentials, reviewed tool revisions and
current resource authorization. They add no external write capability.

No before/after performance measurements were taken, and no speed or throughput
improvement is claimed. Conservative discovery revalidation remains enabled.
See [the architecture tree](mcp-decisions.md#ownership-and-invariants) for current
ownership and the same document's status table for remaining implementations.

No commits or pushes were performed; there are no commit hashes for this pass.
