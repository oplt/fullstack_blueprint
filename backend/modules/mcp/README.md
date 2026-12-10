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
`AI_MCP_MAX_CONCURRENT_CALLS` (5 across workers), `AI_MCP_MAX_RESPONSE_BYTES`
(1048576 per response), and argument/schema byte limits (65536 each). Redis
enforces deployment, server host, and principal quotas before opening a session.
Saturation returns 429 with `Retry-After`. An unavailable limiter returns 503.
The deadline includes admission and session work. Agent/run deadlines may impose
a shorter upper bound.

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
bounded remote metadata changes or a removed name reappears. Removed entries stay
as tombstones; legacy fingerprint formats cannot execute until rediscovery and
approval. Every invocation verifies the descriptor in the same remote session,
then rechecks local authorization immediately before `call_tool`. No database
transaction can atomically cancel a request already sent to the server.

Each persisted catalog is limited to 64 names (active tools plus tombstones)
and 4 MiB of ASCII-escaped JSON, including schemas. Removed tools retain only
their name and revision markers. Overflow returns 409 without replacing the
catalog, resetting revisions, or changing consent. Health checks compare only
live descriptors, so retained tombstones do not imply catalog drift.

For byte overflow, reduce the active descriptor/schema size at the reviewed
server. For exhausted name history, revoke the old connection, have an operator
review and enable the existing `AI_MCP_MULTIPLE_ACCOUNTS` gate, then connect a
new account without `reconnect_connection_id`. Verify that the returned
connection ID differs, review consent, and recreate workflows against that ID.
The operator can restore the single-account gate afterward. Reconnecting the
old ID or rotating its credentials deliberately preserves its history and
cannot clear this limit. Do not edit catalog JSON or prune revision markers.

Tool schemas use a bounded Draft 2020-12 subset. References may point to local
definitions via JSON Pointer. Alternate dialects, schema IDs and anchors,
regex keywords, unique array checks and unevaluated keywords are rejected.
Argument limits cover UTF-8 bytes, depth, collection size and validation work.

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
resolved at call time and never exposed to the model. Fresh personal chats can
select one account explicitly. Such turns reject application context and prior
conversation history. The runtime blocks outbound calls after native retrieval
and blocks switching personal destinations within one run. Confidential page or
voice sources tighten processing policy before any provider or external call.
Sensitive application data remains ineligible for MCP disclosure.

MCP workflows remain restricted to one personal connection without native tools.
Definitions bind reviewed descriptor fingerprints server-side; execution checks
them again. Changed fingerprints or old definitions without a fingerprint binding
require recreating the definition after review. External writes remain denied
because durable dispatch/outcome reconciliation is not implemented. Native and
external read replays execute authorization again rather than return cached data.

Administrators can add `read_tool_policies` to an allowlisted tool to disable it,
require verified provider scopes, or shorten its timeout. Policies apply to one
personal destination and change the authorization fingerprint. Manually entered
tokens do not establish verified scopes. The scope requirement fails closed
until the integration records a verified grant.

Connection responses include only verified `granted_scopes`, never credentials.
An active, correctly bound credential with no verified scopes is distinct from
missing or revoked credentials: the latter makes the response unhealthy and
every tool ineligible. List and mutation responses use the same eligibility
rules, including connection health and supported model-facing schemas.
`executable` indicates eligibility to approve/use a tool; actual dispatch also
requires `approved`. Credential rotation and manual reconnect clear previous
verified scopes and consent because a new manually supplied token proves neither.

## Provider verification

The [Google Workspace tool reference](https://developers.google.com/workspace/guides/mcp-server-tools)
documents the Gmail, Drive, and Calendar read tools suggested by the presets.
The [Google endpoint guide](https://developers.google.com/workspace/guides/configure-mcp-servers#handle-user-approvals-with-form-elicitation)
describes the limited `/mcp/v1self` fallback for hosts without form elicitation.
The [GitHub remote guide](https://github.com/github/github-mcp-server/blob/main/docs/remote-server.md#url-path-parameters)
documents the `/readonly` suffix. These references establish the suggested
configuration. Release acceptance still requires live discovery and restricted
account tests for each provider, including a denied access case.
Slack, Microsoft, and Notion remain configuration presets.

## Upgrade and troubleshooting

Apply Alembic revision `0036` for ordered health attempts, pagination indexes,
and existing environment override fingerprint compatibility. Catalog revisions
live in the existing JSON column, and revocation timestamps remain on the shared
integration row. Existing descriptor-derived IDs are intentionally not transferred
to new name-derived IDs: rediscover and reapprove tools, then recreate affected
agent definitions. This fails closed without deleting credentials or connections.
Rolling back to an older artifact also requires rediscovery/reapproval.

Integration credential envelopes retain key identity and encryption version.
Configure `INTEGRATION_CREDENTIAL_PREVIOUS_KEYS_JSON` with retained prior secrets
when changing the active key. Keep legacy JWT/MCP keys until existing ciphertext
has been explicitly rewritten and verified; changing a key does not rewrite rows.

On a trusted deployment shell, run:

```sh
backend/.venv/bin/python -m backend.scripts.mcp_credentials rewrap --owner USER_ID --connection CONNECTION_ID
backend/.venv/bin/python -m backend.scripts.mcp_credentials revoke --owner USER_ID --connection CONNECTION_ID
```

Rewrap verifies the envelope before writing and can be repeated safely. Retain
old keys until every active envelope and the required backups have been verified.
Revoke clears local access even when MCP and AI are disabled. Provider tokens
must be revoked separately with the provider. Audit records remain available for
the deployment's retention process. This command never purges the records.

For 409, refresh the catalog and review consent or recreate a stale agent
definition. For 502, check remote reachability and credentials; responses are
sanitized. For 403, check effective organization/source processing policy before
changing permissions. Audit persistence failures increment
`mcp_audit_failures_total` and log a payload-free warning. Existing operation
metrics include outcome counters, duration, queue wait, and active sessions with
bounded labels. The MCP Overview dashboard shows stage latency, saturation and
audit failures. Apply network egress controls in addition to transport checks.

## Protocol test server

`backend/tests/contracts/mcp/test_protocol.py` contains a working isolated FastMCP server
and real SDK initialization, discovery, invocation and changed-descriptor checks.
Run from the repository root:

```sh
backend/.venv/bin/python -m pytest backend/tests/contracts/mcp/test_protocol.py -q
```

It replaces only HTTP transport with ASGI transport, needs no credentials, and
does not expose an unauthenticated server on a network port. Transport security
has separate tests in `backend/tests/contracts/mcp/test_transport.py`; transaction and concurrency tests
require disposable PostgreSQL/pgvector.

## Inbound MCP status

Blueprint does not expose an authenticated inbound MCP server. The existing
FastMCP fixture is local test-only ASGI protocol coverage and is never mounted
as an application route. Inbound MCP requires a separate product use case,
verified issuer/audience/token scopes, a default-off deployment flag, isolated
session and origin handling, and security review. It must not expose raw
credentials or the full backend catalog.

## MCP-C03 resources and prompts status

The read-only MVP does not expose MCP resources, prompts, subscriptions or
automatic RAG ingestion. Server configurations reject resource/prompt,
elicitation, sampling and roots capability declarations. Remote resource links
and prompt definitions cannot be fetched or automatically indexed through the
MCP adapter.

## MCP-A12 release verification status

The real-SDK protocol test is not a deployment benchmark or live-provider readiness
claim. Production release evidence additionally requires disposable PostgreSQL,
Redis, migration upgrade/rollback and container-network runs. The deterministic
tool-budget test records candidate count, selected count and serialized catalog
bytes for the 32-account/32-tool worst case. It does not claim latency or model
throughput until measured in a deployed environment.
