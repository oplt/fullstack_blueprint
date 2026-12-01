# Memory architecture decisions

## Mem0 stays optional

Mem0 is a memory engine, not the application's source of truth for ownership,
policy or provenance. The application keeps a provider-neutral `MemoryProvider`
surface (hosted Mem0, self-hosted/OSS Mem0, degraded null mode). Provider
selection is configuration-driven so an installation can run without any
external memory transmission. Enabling an external provider is an explicit
deployment decision; switching modes never silently forwards existing content.

## PostgreSQL is the native registry

`memory_registry` and `memory_audit_logs` are authoritative for authorization,
provenance, status, retention and version references. Canonical memory content is
authoritative in the configured provider. This avoids two competing sources of
truth while still allowing a future native pgvector provider to adopt the same
service contract. Retrieval always re-authorizes provider rows against the
registry, so a provider response alone cannot grant access.

## The application owns extraction and governance

Regex extraction was replaced with validated structured extraction through the
canonical AI gateway. The application owns:

- prompt versioning (`memory/prompts.py`),
- candidate validation and secret filtering,
- server-side scope resolution (never model-supplied identity),
- consolidation decisions,
- retrieval ranking and context budgeting,
- consent, retention and deletion semantics.

Mem0 is invoked with non-inferring persistence so Mem0 and the application do not
independently extract and consolidate the same input.

## Consolidation is conservative and reversible

Consolidation picks `add`, `merge`, `supersede` or `none` using deterministic
rules first: normalized content hashes, token similarity, entity/preference
dimensions and negation checks. Superseding marks the registry record
`superseded` and preserves it for history; it does not destroy canonical
content silently. A model may propose consolidation in a future extension, but
it can never execute a deletion or database mutation directly.

## Provider synchronization

PostgreSQL and an external Mem0 service cannot share a transaction. Current
writes require provider success before the registry is finalized, so a failed
provider write never leaves an authorized memory record. Background extraction
uses an idempotency lease keyed by source message id to prevent duplicate jobs.
A durable outbox is the recommended next step for high-volume deployments; it is
not enabled by default because the current flow is synchronous and bounded.

## Module boundaries

External modules use `MemoryService` (or the prompt-context/orchestrator
adapters) and never import provider internals or repositories. Memory does not
import API composition. The only cross-module dependency is a lazy import of the
canonical `AiModelGateway` inside extraction, which keeps the memory domain free
of provider SDKs and avoids import cycles.
