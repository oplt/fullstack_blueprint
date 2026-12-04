# MCP hardening and implementation status

This records the supported implementation and remaining work from `mcp.txt`.
It does not certify completion of that document's production-platform checklist.

## Ownership and invariants

```text
backend/api/lifecycle.py                 optional startup validation
backend/modules/identity/               authenticated organization membership/policy
backend/core/processing_policy.py       effective confidentiality restrictions
backend/core/safe_http.py               HTTPS, public DNS pinning, origin binding
backend/core/http_response_limits.py    bounded response consumption
backend/modules/integrations/           encrypted credentials and integration auditing
backend/modules/mcp/
  registry.py                           curated servers, stable IDs, descriptor revisions
  router.py                             authenticated connection-management API
  service.py                            lifecycle, generation checks, transaction phases
  repository.py                         owner-scoped persistence and compare-and-set
  client.py                             optional SDK and conservative catalog verification
  tools.py                              shared typed-registry adapter and revision binding
  policy.py / metrics.py                remote policy guard and bounded telemetry
backend/modules/agents/                 existing runtime, approvals and durable workflows
backend/modules/ai/                     existing gateway and explicit chat routing
frontend/src/features/integrations/mcp/ connection review, consent, credentials, activity
frontend/src/features/ai/workspace/     explicit connection selection and streaming
```

Primitive connection state is captured before rollback. Integration locks precede
connection locks. External I/O occurs after transaction release. Generation guards
prevent late network responses from overwriting consent, rotation, or revocation.
Admission checks run before SDK initialization; a fresh authorization check runs
after same-session discovery and immediately before `call_tool`. No database lock
crosses network I/O. Process-local revocation signals cancel queued operations
best-effort; the database check covers other workers. This minimizes the race
but cannot atomically cancel an HTTP request already sent. Results are withheld
if consent or credentials change.

Stable name-based identities require independent descriptor binding. Executable
fingerprints include full bounded description, input/output schemas, annotations
and a format version. Workflow bindings include the local monotonic tool revision.
Catalog changes invalidate consent; workflow definitions capture
fingerprints server-side and reject changed revisions even after reapproval.
There is no automatic transfer of old hashed-ID consent or workflow definitions.

Read handlers must revalidate resource authorization on replay. Cached results
cannot bypass a revoked membership or resource permission. External writes stay
disabled until durable dispatch and uncertain outcomes have an implemented,
tested reconciliation strategy. Shared approval queues preserve all pending calls.

Revocation keeps connection metadata and audit access while invalidating encrypted
credentials immediately. Reconnect reuses the retained row, resets consent and
advances generation. This requires no schema changes: catalog versions use JSON
and the integration row already records revocation time.

## Work remaining from the requested platform

| Requested area | Current status and limitation |
| --- | --- |
| P0-01/02 rollback and locking | Existing snapshot/lock fixes verified with real PostgreSQL; connect transaction gap fixed and lifecycle race coverage added. |
| P0-03 routing | Explicit and legacy MCP bypass retrieval; private page/voice restrictions preserved before streaming; missing selection rejected. |
| P0-04 organization policies | Existing membership dependency and workflow policy persistence retained; route-level policy tests added. Organization-owned connections and complete membership-change E2E coverage remain absent. |
| P0-05 pending calls | Existing queue/checkpoint implementation verified with the three-call approval regression. |
| P0-06 replay/writes | Native read authorization replay fixed; external writes remain disabled. Durable external-action state and provider reconciliation remain unimplemented. |
| P0-07 credentials | Existing versioned shared cipher and previous-key support verified. Automated credential rewrite/key-rotation jobs remain absent. |
| P1-01 health ordering | Health-attempt fence and unchanged-catalog behavior implemented; PostgreSQL race tests pass. |
| P1-02 catalog identity | Canonical fingerprint and security epoch implemented; configuration tests pass. Deployment reset/upgrade scenarios still need broader verification. |
| P1-03 bounds | Active/archived keyset pages, exact account lookup, and bounded relevance selection implemented; focused tests pass. No prompt growth benchmark. |
| P1-04 admission | Redis principal/server/global leases fail closed and release on cancellation; disposable Redis tests pass. No latency or throughput benchmark. |
| P1-05 results/errors | Typed remote errors and bounded structured results implemented. Platform 503 now maps to a transient AI error. Full audit-failure and provider-error matrix remains open. |
| P1-06 transport | Local TLS, origin and response-budget contract tests pass. Deployment egress ACL and live provider transport remain unverified. |
| P1-07 credentials | Owner-scoped rewrap/revoke maintenance CLI and disabled-feature cleanup implemented; PostgreSQL test passes. No retention/purge policy. |
| P1-08 OAuth | Open. No PKCE/state store, registered GitHub host app, token exchange, or refresh flow. OAuth remains unavailable. |
| P1-09 accounts | Open. One personal connection per server; no multiple-account or organization ownership migration. |
| P1-10 providers | [Google tool reference](https://developers.google.com/workspace/guides/mcp-server-tools) and [GitHub remote configuration](https://github.com/github/github-mcp-server/blob/main/docs/remote-server.md) were checked for preset names and read-only endpoints. No authenticated live tools/list or provider smoke tests; presets remain suggestions. |
| P1-11 frontend | Consent revision guard, schema review, activity pagination and connection selection are implemented; focused Vitest tests pass. Browser account-switch and accessibility checks remain open. |
| P1-12 policy/metrics | Curated read-only tool policy, bounded metric labels and dashboard exist. Rich destination/effect policy and production alert validation remain open. |
| P2-01 external writes | Unavailable. The typed registry rejects external writes before handlers run. Durable provider receipts, unknown-outcome reconciliation, exact action review, and live provider tests are missing. |
| P2-02 mixed workflows | Unavailable. Definitions still reject native/MCP mixtures and multiple external connections. Scoped transfer policy and resumed multi-connection authorization are missing. |
| P2-03 resources/prompts | Unavailable. No approved resource URI/consent model, bounded resource reader, prompt trust boundary, or revocation-aware RAG connector exists. |
| P2-04 inbound server | Unavailable. No separate inbound capability, verified client token issuer/audience, export allowlist, or authenticated SDK protocol tests exist. |
| P2-05 messaging/meetings/RAG | Existing native modules remain separate. No authenticated MCP account selection, external action approval, or revocation-aware ingestion is wired into them. |
| P2-06 MCP Apps | Optional and unavailable. No isolated UI origin, CSP/bridge, or sandbox tests exist. |

These are missing implementations, not claims that provider credentials alone
would complete them. They must remain unavailable until their security controls
and tests exist. No new frameworks, services or dependencies were introduced.

See [the module guide](../../backend/modules/mcp/README.md) for configuration,
upgrade behavior, trust boundaries, and troubleshooting. See
[verification and changed files](mcp-verification.md) for this change's evidence.
