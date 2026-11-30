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
The dispatch check establishes ordering; immediate remote cancellation is not
guaranteed after dispatch. Results are withheld if consent changes during a call.

Stable name-based identities require independent descriptor binding. Executable
fingerprints exclude local revision metadata and include name, schema and
description. Catalog changes invalidate consent; workflow definitions capture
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
| P1-01 concurrency | Existing process semaphore includes wait in timeout; no distributed/per-principal MCP admission limits. |
| P1-02 discovery | Conservative same-session descriptor revalidation retained. No reliable server revision protocol or authorized session reuse implemented. |
| P1-03/04 transport | Existing raw-body/JSON/schema work limits, compression rejection, origin restriction and DNS pinning retained and tested. No live TLS/egress or decompression-compatible deployment test. |
| P1-05 classification | Administrator read allowlist plus denylist retained; no richer per-tool data-class/scope policy model. |
| P1-06 identities | Stable ID, persisted catalog version, consent invalidation and workflow fingerprint binding implemented. Older workflows require explicit recreation. |
| P1-07 observability | Existing bounded operation/queue/session/audit-failure metrics retained. Full requested dashboard, denial/schema/cache metrics and correlation audit expansion remain absent. |
| P1-08 OAuth | Not implemented: no PKCE/state storage, issuer/resource validation, provider configuration, or concurrent refresh workflow. No OAuth capability is enabled. |
| P1-09 accounts | One personal connection per configured server; no organization ownership or multiple-account schema/migration. |
| P1-10 revocation | Soft revocation, credential invalidation, retained activity and reconnect implemented. Configurable retention purge and disabled-feature HTTP maintenance route remain absent. |
| P1-11 selection | Native assistant still has its existing bounded hardcoded tool/keyword selection. Dynamic authorized capability selection remains unimplemented. |
| P1-12 mixed workflows | Existing single-external/no-mixing restriction retained; no cross-tool classified data-flow authorization. |
| P1-13 writes | Disabled; depends on durable dispatch, provider idempotency, exact destination approval and unknown-outcome handling. |
| P1-14 frontend state | Existing shared invalidation and conflict review retained; clean draft revision reset fixed. Full conflict/health-mutation E2E coverage remains absent. |
| P1-15 chat | Existing capability-gated fetching retained; explicit mode sent, unavailable selection kept visible and blocked on send. |
| P1-16/17 tests | PostgreSQL lifecycle/races and real SDK protocol tests added; browser OAuth/account-switching/write-approval matrix cannot pass with these features unimplemented. |
| P1-18 performance | No performance claims or benchmarks. Revalidation retained for correctness; larger quotas, catalog selection and distributed limits remain unimplemented. |
| P1-19 optional deployment | Existing disabled-by-default capability and optional dependency retained; startup catalog/key/SDK validation added. Advanced deployment profiles remain unsupported. |
| P1-20 documentation | Module guide, architecture/status and verification report added; guide includes isolated protocol test server. |
| P2-01/02 protocol/server | Resources/prompts and authenticated inbound MCP server are not implemented. Server export needs scoped client tokens and explicit per-tool export policy. |
| P2-03/04 providers/messaging | Curated server configuration retained; no new verified provider adapters or messaging-agent execution. Existing messaging transport is unchanged. |
| P2-05/06 UI expansion | Existing personal connection UI retained; no OAuth/account/organization/write-approval or MCP agent-configuration UI expansion. |

These are missing implementations, not claims that provider credentials alone
would complete them. They must remain unavailable until their security controls
and tests exist. No new frameworks, services or dependencies were introduced.

See [the module guide](../../backend/modules/mcp/README.md) for configuration,
upgrade behavior, trust boundaries, and troubleshooting. See
[verification and changed files](mcp-verification.md) for this change's evidence.
