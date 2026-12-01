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

Legacy request fields (`assistant_mode`, `intent_mode`, `retrieval_mode`,
`mcp_connection_id`, and system prompts from clients) are accepted only as a
compatibility adapter. `retrieval_mode=required` prefetches evidence for
dedicated clients, and a legacy MCP selection is treated as a connection scope
that still fails closed when MCP or external-tool policy is disabled. The
manual mode selector and `mcp:` prefix are no longer required.

Use `backend/.venv/bin/python -m pytest backend/modules/ai/tests` from the repository root.
