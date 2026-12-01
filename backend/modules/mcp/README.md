# Optional MCP client

The supported integration is a personal, administrator-curated, read-only MCP
client. It uses the shared AI gateway, agent runtime, typed tool registry,
integration credential store, processing policies, and audit events. OAuth,
organization-owned accounts, external writes, resources/prompts, and an inbound
Blueprint MCP server are not implemented. See the [implementation status](../../../docs/architecture/mcp-decisions.md).

## Configuration

Install the existing backend `mcp` extra with uv when provisioning an MCP
deployment. The SDK remains optional in core deployments. Set these server-side:

```dotenv
AI_ENABLED=true
INTEGRATIONS_ENABLED=true
AI_MCP_ENABLED=true
AI_MCP_ALLOWED_HOSTS=["tools.example.com"]
AI_MCP_SERVERS_JSON=[{"name":"research","enabled":true,"endpoint":"https://tools.example.com/mcp","auth":"bearer","read_only_tools":["search"]}]
```

The endpoint above is illustrative; replace it with an actual reviewed server.
Supply `INTEGRATION_CREDENTIAL_KEY` through the deployment's secret manager (at
least 32 characters). `AI_MCP_CREDENTIAL_KEY` remains a supported fallback for
existing installations. Enabled deployments validate keys, server configuration,
and SDK availability at startup. Also enable the AI module in platform settings.
`AI_MCP_ENABLED` defaults to false. There are no supported write/OAuth/server
enablement flags; setting invented environment variables does not enable them.

Existing budgets are `AI_MCP_CONNECT_TIMEOUT_SECONDS` (3),
`AI_MCP_DISCOVERY_TIMEOUT_SECONDS` (10), `AI_MCP_CALL_TIMEOUT_SECONDS` (30),
`AI_MCP_MAX_CONCURRENT_CALLS` (5 per process), `AI_MCP_MAX_RESPONSE_BYTES`
(1048576), and argument/schema byte limits (65536 each). The SDK operation timeout
includes semaphore wait. Agent/run deadlines may impose a shorter upper bound.

Never place bearer tokens in server URLs, browser storage, or source control.
Users supply tokens through the connection dialog; credentials are encrypted by
the integrations module and absent from public connection schemas.

## Connection and consent lifecycle

Connect verifies the remote server before persisting credentials. Discover tools,
review them, then save explicitly selected approvals. Only locally allowlisted
read tools can enter the registry. Remote descriptions are displayed for review;
model tool descriptions use administrator metadata. An allowlisted name is an
administrator trust decision, not proof that the remote implementation is safe.

Consent updates require `version`, the reviewed connection generation, on
`PUT /api/v1/mcp/connections/{id}/tools`. Missing versions receive 422; stale
versions receive 409. Refresh and review a conflicting draft before resubmission.
Tool IDs identify a connection and remote name. Tool `version` increments when
the schema or description changes; any such change removes its prior consent.
Every invocation still verifies the descriptor in the same remote session before
dispatch. There is no catalog/session cache that weakens this check.

Credential rotation verifies the candidate outside a database transaction, locks
the integration before the connection, checks generation, and clears approvals.
Discovery and health checks use generation-guarded updates. No MCP remote request
needs an open database transaction. A call whose consent changes during execution
discards the result; revocation cannot undo a request already received remotely.

Disconnect deletes encrypted credentials, clears approvals, increments generation,
and retains the revoked connection and integration audit history. The activity
endpoint remains usable while MCP is enabled. Reconnect reuses the connection and
requires fresh consent. No automatic retention purge is implemented. When MCP is
disabled its HTTP routes are absent; the internal `McpService.disconnect` remains
usable by trusted application maintenance code without a remote call or key.
There is no public cleanup endpoint while the capability is disabled.

## Chat and workflows

Chat may send an explicit `mcp_connection_id` to narrow automatic discovery.
There is no assistant mode and no `mcp:` prompt prefix: MCP is an authorized
capability selected by the model like any other tool. External tools are only
discovered when MCP is enabled and the active processing policy permits external
read-only tools. Their metadata and results are untrusted data; credentials are
resolved at call time and never exposed to the model. Conversation and page
context remain available for tool selection under the same processing policy,
and confidential page or voice sources still tighten that policy before any
provider or external call.

MCP workflows remain restricted to one personal connection without native tools.
Definitions bind reviewed descriptor fingerprints server-side; execution checks
them again. Changed fingerprints or old definitions without a fingerprint binding
require recreating the definition after review. External writes remain denied
because durable dispatch/outcome reconciliation is not implemented. Native and
external read replays execute authorization again rather than return cached data.

## Upgrade and troubleshooting

No database schema migration is required for these corrections. Catalog revisions
live in the existing JSON column, and revocation timestamps remain on the shared
integration row. Existing descriptor-derived IDs are intentionally not transferred
to new name-derived IDs: rediscover and reapprove tools, then recreate affected
agent definitions. This fails closed without deleting credentials or connections.
Rolling back to an older artifact also requires rediscovery/reapproval.

Integration credential envelopes retain key identity and encryption version.
Configure `INTEGRATION_CREDENTIAL_PREVIOUS_KEYS_JSON` with retained prior secrets
when changing the active key. Keep legacy JWT/MCP keys until existing ciphertext
has been explicitly rewritten and verified; changing a key does not rewrite rows.

For 409, refresh the catalog and review consent or recreate a stale agent
definition. For 502, check remote reachability and credentials; responses are
sanitized. For 403, check effective organization/source processing policy before
changing permissions. Audit persistence failures increment
`mcp_audit_failures_total` and log a payload-free warning. Existing operation
metrics include outcome counters, duration, queue wait, and active sessions with
bounded labels. Apply network egress controls in addition to transport checks.

## Protocol test server

`backend/tests/contracts/mcp/test_protocol.py` contains a working isolated FastMCP server
and real SDK initialization, discovery, invocation and changed-descriptor checks.
Run from the repository root:

```sh
backend/.venv/bin/python -m pytest backend/tests/contracts/mcp/test_protocol.py -q
```

It replaces only HTTP transport with ASGI transport, needs no credentials, and
does not expose an unauthenticated server on a network port. Transport security
has separate tests in `test_mcp_transport.py`; transaction and concurrency tests
require disposable PostgreSQL/pgvector.
