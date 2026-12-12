# Architecture audit

Status: baseline verified against the checkout before the staged boundary
changes on 2026-12-11. This document covers the investigations in sections 1
and 2 of `prompt.txt`. The planned boundaries and implementation progress are
in the [target architecture](target-architecture.md).

## Scope and evidence

The audit inspected the applicable `AGENTS.md` files, backend architecture
policy, source packages, ORM models, composition roots, workers, provider
adapters, frontend source, generated OpenAPI artifacts, architecture checks,
and CI workflows. The existing user modification to `prompt.txt` was preserved.

Checks executed during the audit:

- `backend/.venv/bin/python backend/scripts/check_architecture.py` — passed;
  29 route adapters.
- `backend/.venv/bin/lint-imports .importlinter --no-cache` — passed; 368 files,
  1,425 dependencies, four contracts kept.
- `frontend/npx depcruise --config .dependency-cruiser.cjs src --output-type err`
  — failed as designed by the configuration; 510 modules, 2,351 dependencies,
  88 violations and one reported circular dependency.

The backend graph below is an absolute-import graph of production code. Relative
imports inside a module are omitted from the cross-module graph. Dynamic imports,
ORM foreign keys and runtime task registration are listed separately because
ordinary import analysis cannot see their complete behavior.

## Current architecture map

### Backend

| Area | Actual ownership and entry points |
| --- | --- |
| `backend/api` | FastAPI composition (`main.py`, `router.py`, `capabilities.py`), lifecycle, OpenAPI and authenticated observability routes. |
| `backend/core` | Configuration, database sessions and transactions, Redis/cache primitives, security, storage, pagination, middleware, errors and observability. `core/resource_cache.py` and `core/features.py` also contain business/capability concerns. |
| `backend/core/db` | SQLAlchemy base, request/worker session factories, vector search and a transaction helper. There are no top-level `backend/db` or `backend/lib` packages. |
| `backend/modules` | `admin`, `agents`, `ai`, `calendar`, `capabilities`, `events`, `identity` (including organizations), `integrations`, `mcp`, `meetings`, `memory`, `messaging`, `notes`, `notifications`, `projects`, `rag` and `speech`. `platform` is present but has no implementation files. |
| `backend/workers` | Celery app/task registration, async dispatch, worker health and task entry points. Tasks delegate to module jobs and services. |
| `backend/alembic` | Imports every model package in `env.py:16-35` so all tables contribute to shared `Base.metadata`. |

The practical backend dependency direction is:

```text
api.main -> api.router -> capability registry -> optional module routers
         -> api.lifecycle -> provider/runtime initialization and worker dispatch
         -> api.openapi -> active FastAPI routes

workers.celery_app -> workers.tasks -> module jobs/services
alembic.env -> core.db.base + every module's models
modules -> core/db + other modules' models, repositories, services and providers
core.observability -> workers.health
```

The module graph has substantial reciprocal edges. Representative verified
reciprocal module dependencies include `agents <-> ai`, `agents <-> calendar`, `agents <-> meetings`,
`agents <-> projects`, `ai <-> events`, `ai <-> memory`, `events <-> meetings`,
`memory <-> messaging`, `memory <-> rag`, `meetings <-> speech`,
`identity <-> notifications` and `notes <-> speech`. The complete reciprocal
pair count from the production absolute-import scan is 21; the agent tool hub
is a major contributor. These are package-level edges, not proof of Python
import-time cycles.

Important cross-module adjacency (all edges are present in the scan, not merely
examples):

```text
admin         -> capabilities, events, identity, notifications
agents        -> ai, calendar, identity, mcp, meetings, memory, notes, projects, rag, speech
ai            -> admin, agents, events, identity, mcp, memory, projects, rag, speech
calendar      -> agents, identity, projects
events        -> ai, meetings, rag
identity      -> notifications
integrations  -> capabilities, identity
mcp           -> admin, agents, ai, capabilities, identity, integrations
meetings      -> agents, ai, events, identity, memory, projects, rag, speech
memory        -> ai, identity, meetings, messaging, projects, rag, speech
messaging     -> ai, identity, integrations, memory, projects
notes         -> agents, ai, identity, projects, speech
notifications -> identity
projects      -> agents, identity, notifications
rag           -> agents, ai, events, identity, memory, projects
speech        -> agents, ai, events, identity, meetings, notes, rag
workers       -> ai, events, meetings, memory, notifications, rag, speech
```

### Frontend

`src/main.tsx` enters `app/providers.tsx`, which composes routing, auth,
configuration, i18n and query infrastructure. `src/app/router.tsx:14-45`
lazy-loads feature pages and `src/app/router.tsx:55-86,240-280` composes route
guards, redirects and capability gates.

The actual top-level areas are `app`, `pages` (empty in this checkout),
`features`, `components`, `shared/speech`, `api`, `config` (not present),
`lib`, `i18n`, `types`, `mocks` and `test`. Features present are `admin`,
`agents`, `ai`, `billing`, `calendar`, `capabilities`, `dashboard`, `identity`,
`integrations`, `meetings`, `memory`, `messaging`, `notifications`,
`observability`, `platform`, `projects` and `rag`.

The intended shared direction is mostly visible:

```text
app -> features + shared UI + lib + i18n
features -> lib + components + shared/speech
api -> lib/api + generated OpenAPI types
shared/speech -> lib/api
```

The actual feature graph adds cross-feature and feature-to-`app` edges, notably
AI/RAG/agents/projects/calendar/dashboard/identity/notifications/messaging and
capabilities. `src/lib/capabilities.ts` and `src/app/configuration.ts` also
form a cycle.

The API contract flow is:

```text
backend/scripts/export_openapi.py
  -> frontend/src/lib/generated/openapi.json
  -> frontend/scripts/generate-api-types.mjs
  -> frontend/src/lib/generated/types.ts
  -> handwritten feature API wrappers -> src/lib/api.ts -> fetch
```

The committed all-feature contract currently contains 193 paths, 242 operations
and 262 schemas. The transport still accepts arbitrary string paths and casts
decoded JSON to the caller's unconstrained generic type.

## Verified findings

Severity uses High for a boundary, security or reliability defect that can
produce incorrect behavior or prevent independent customization; Medium for
material coupling or enforcement gaps; Low for documentation or coverage gaps.

### B1 — High: router persistence rule misses a real session operation

`backend/modules/messaging/router.py:373-387`, symbol
`rotate_installation_route`, calls `await db.refresh(row)` at line 386.
`backend/scripts/check_architecture.py:15-22` checks `add`, `commit`, `delete`,
`execute`, `flush`, `rollback` and `scalar`, but not `refresh`; the checker
therefore passes while a router performs persistence/session work.

Proposed solution: make the route checker cover all relevant session operations
and add a focused regression test for `refresh` and equivalent aliases.

### B2 — High: modules import other modules' internal repositories and ORM entities

The configured contracts prohibit modules from importing `backend.api`, but do
not prohibit module-to-module imports of `models.py`, `repository.py`, or
provider implementations. Verified examples are:

- `backend/modules/projects/service.py:17-19` constructs `UsersRepository` and
  `NotificationsRepository` directly.
- `backend/modules/projects/repository.py:8-9,86-93` imports `identity.models.User`
  and joins it to project tables.
- `backend/modules/calendar/service.py:21-25` imports project models,
  repository, schemas and service.
- `backend/modules/memory/sources.py:8-13` imports ORM models from AI, meetings,
  messaging and speech.
- `backend/modules/speech/deletion.py:10-15` imports AI, meetings and notes ORM
  models and a RAG repository.
- `backend/modules/ai/jobs.py:135-137` imports the events ORM model and
  repository.

This leaks persistence entities across module interfaces and makes the
reciprocal graph above executable coupling rather than documented integration.
The target seam is a narrow public contract/facade or typed DTO; persistence
joins that remain necessary should be explicitly owned and documented.

### B3 — High: the projects reference implementation is not a boundary reference

`projects/service.py` owns use-case orchestration but also raises FastAPI
`HTTPException` (`:5`, and multiple use-case branches), constructs identity and
notification repositories (`:17-19`), owns `commit: bool` branching (`:40-55`,
`:167-203`) and performs cross-module cache invalidation. The repository joins
identity ORM entities (`repository.py:86-93`).

Proposed solution: retain the simple vertical slice, but expose project access
and member/notification interactions through explicit public contracts and move
transport translation to the router. Use the reference implementation as the
first boundary migration, with compatibility tests for existing status codes.

### B4 — High: application services and domain-like code depend on HTTP types/errors

FastAPI transport concerns occur outside routers, including:

- `backend/modules/identity/service.py:1` and `projects/service.py:5` for
  `HTTPException`.
- `backend/modules/calendar/service.py:4` and `notifications/service.py:8`.
- `backend/modules/notes/service.py:45`.
- `backend/modules/rag/ingestion.py:12` for `HTTPException` and `UploadFile`.
- `backend/modules/speech/service.py:17` for `UploadFile`.
- `backend/modules/ai/document_service.py:7` for `HTTPException` and `UploadFile`.

This prevents non-HTTP entry points from using the same application contract
without importing FastAPI. Introduce typed application errors and transport
adapters only where they remove a concrete coupling; do not mechanically wrap
every existing function.

### B5 — Medium: core owns domain-specific cache policy

`backend/core/resource_cache.py:12-31,85-98` defines user-profile, project-list,
calendar-item and user-directory cache keys and invalidators. Projects,
calendar and identity services call those domain-specific operations
(`projects/service.py:10-16`, `calendar/service.py:8-12`,
`identity/service.py:4-10`). RAG and memory already keep their own cache modules.

The generic Redis implementation belongs in core, but cache identity and
invalidation policy belong with the owning module. The split currently obscures
ownership and makes transaction-lifecycle correctness hard to enforce.

### B6 — Medium: capability metadata, deployment policy and HTTP errors are mixed

`backend/core/features.py:21-37,60-133,136-397` combines capability metadata,
settings evaluation, router/factory string references, permissions, worker and
database metadata, public manifests and `HTTPException` (`:13,95-97`).
`backend/modules/capabilities/__init__.py:3-8` simply re-exports this core
implementation, so the module/core ownership boundary is ambiguous.

The proposed direction is separate capability metadata/registration from
deployment evaluation and API error translation, with one registry as the
source of truth.

### B7 — Medium: injected router settings and global settings disagree

`backend/api/router.py:16-24,28-35,52-58` uses the injected
`capability_settings` to decide which routers are mounted, but
`require_ai_module()` at `:12-14` checks the module-global `settings`. A test or
alternate composition root can mount AI using one settings object while the
request dependency evaluates another. The same router factory also creates the
module-global `api_router` at `:65`.

Proposed solution: make request-time capability dependencies use the same
composition-bound settings/registry context as router construction.

### B8 — Medium: integration feature gating is inconsistent

`backend/api/router.py:9,61` always imports and mounts
`backend/modules/integrations/router.py:1-8`. `INTEGRATIONS_ENABLED` exists in
`backend/core/config.py:268`, and service code checks it, but the capability
registry has no registered integrations router; it only describes
`reusable_capabilities` and separate `webhooks`/`api_keys` metadata.

Verified with a minimal disabled configuration: API-key and webhook routes are
still present under `/api/v1/integrations`. Route availability and service-level
feature availability can therefore disagree.

### B9 — Medium: transaction ownership is not uniform or enforced

`backend/core/db/transaction.py:1-51` documents the desired policy—repositories
flush and application services own commit/rollback—but production behavior is
broader:

- `backend/modules/mcp/configuration.py:186-208` commits in a configuration
  use-case function.
- `backend/modules/messaging/worker.py:915-1059` owns many commit/rollback
  transitions inside a worker workflow and calls an AI service with
  `commit=True` (`:1008-1017`).
- `backend/modules/rag/jobs.py:140-174` commits worker state directly.
- `backend/modules/projects/service.py` exposes `commit: bool` on use cases.

Request sessions are correctly request-scoped in
`backend/core/db/dependencies.py:10-20`, but there is no architecture check or
module contract proving one transaction owner per use case, nor a systematic
rule that external side effects and cache invalidation occur after commit.

### B10 — Medium: core depends on worker implementation details

`backend/core/observability/health.py:11` and
`backend/core/observability/service.py:24` import `backend.workers.health`.
This reverses the documented core/worker direction and is not covered by the
four import-linter contracts. A small health port owned by core or an API-level
adapter would make the direction explicit.

### B11 — Medium: optional and runtime dependencies are not represented in the
static architecture graph

Runtime edges include:

- Registry-controlled router import in `backend/api/capabilities.py:42-46`.
- Feature-gated lifecycle imports in `backend/api/lifecycle.py:48-113`.
- Deferred task resolution in `backend/workers/async_dispatch.py:44-47` and
  `backend/workers/tasks.py:173-175`.
- Optional provider imports in `backend/modules/speech/diarization.py:49-58`
  and `backend/modules/memory/provider_adapters.py:28-39,128-134`.
- Capability-selected RAG factory loading in
  `backend/modules/ai/document_service.py:88-95`.

The router allowlist is registry-controlled and tested, but no check validates
runtime dependency direction or that disabled capabilities cannot be imported by
mandatory paths. Provider registration is also eager inside
`backend/modules/ai/providers/__init__.py:3-11`.

### B12 — Medium: architecture enforcement covers only a subset of intended rules

`.importlinter` has four contracts: domain independence for memory/RAG,
event-domain independence, core independence from modules, and module
independence from API. It does not enforce internal module boundaries, module
cycles, core-to-worker direction, ORM leakage, transaction ownership, or
runtime imports.

`backend/scripts/check_architecture.py` scans only module production files and
selected route adapters. Its AST checks do not cover `self.db.refresh`, aliased
session variables, all SQL import forms, or the complete API/core/worker source
set. `backend/ARCHITECTURE.md` also describes a known agents-router exception,
while the checker’s `KNOWN_ROUTE_BOUNDARY_EXCEPTIONS` is empty and the current
router has no corresponding direct session operation.

### B13 — Low: API contracts are generated centrally but consumers remain mostly
handwritten

`backend/api/openapi.py:13-25` builds OpenAPI from the composed route tree;
`backend/scripts/export_openapi.py:15-45` enables all optional flags for the
stable contract; and `frontend/scripts/check-api-contract.mjs:17-35` compares
the committed spec and generated types. This is a useful contract seam.

The feature API wrappers still use handwritten string paths and local response
types, while `frontend/src/lib/api.ts:230-237` accepts arbitrary paths and casts
JSON to an unconstrained generic. The generated contract detects stale files,
but it does not type-check the transport or prevent wrapper/endpoint drift.

## Frontend findings

### F1 — High: configuration and capability evaluation form a cycle

`frontend/src/app/configuration.ts:3` imports manifests and IDs from
`frontend/src/lib/capabilities.ts`; the latter imports configuration types at
`frontend/src/lib/capabilities.ts:1-8`. Dependency Cruiser reports:

```text
src/app/configuration.ts -> src/lib/capabilities.ts -> src/app/configuration.ts
```

Move configuration-independent capability identifiers/manifests/types to a
lower-level seam.

### F2 — High: feature and app boundaries are violated in production code

Dependency Cruiser reports `no-cross-feature-imports` and `no-feature-to-app`.
Representative production edges are:

- `features/calendar/api.ts:2` -> `features/projects/api.ts`.
- `features/ai/overviewApi.ts:2` -> `features/rag/api.ts`.
- `features/agents/useAgentWorkspace.ts:2-5` -> AI, projects and RAG APIs.
- `features/calendar/CalendarPage.tsx` -> dashboard and projects.
- `features/projects/ProjectDetailPage.tsx:13` -> AI workspace context.
- `features/integrations/IntegrationsPage.tsx:6` -> messaging.
- `features/identity/ProfilePage.tsx:7` -> notifications.
- `features/projects/ProjectsPage.tsx` and `features/dashboard/DashboardPage.tsx`
  -> `app/routes.ts`.

Some are legitimate application composition, but they are not consistently
isolated behind app-level adapters or narrow feature contracts.

### F3 — Medium: shared-layer coverage is incomplete and test paths pollute rules

`.dependency-cruiser.cjs:4` defines `SHARED` as `shared`, `components/ui`,
`lib` and `utils`, omitting root `components`, `api` and `i18n`. Its layout rule
targets `src/components/layout/`, but actual layout components are under
`src/components/`. The rules also apply to tests, creating false-positive edges
such as `components/ui/Typography.test.tsx -> features/identity/AuthMarketingPanel.tsx`.

Expand shared-layer patterns to the actual tree and exclude test-only imports
from production boundary rules.

### F4 — Medium: frontend capability gating has two models

Typed capability manifests are in `src/app/configuration.ts:6-18` and
`src/lib/capabilities.ts:48-219`, but feature components inspect untyped server
strings directly: `features/integrations/IntegrationsPage.tsx:103-104` checks
`mcp` and `messaging`; `features/ai/workspace/AiAssistantHost.tsx:59,130`
checks `speech` and `mcp`; and `features/identity/ProfilePage.tsx:16` checks
`notifications`.

Use one typed availability contract for routes, navigation and component fetch
gates.

### F5 — Medium: route metadata has multiple sources of truth

Paths and feature metadata are duplicated in `src/app/routes.ts:7-74`,
`src/app/router.tsx:55-86` and `src/lib/capabilities.ts:33-216`. This permits
route, navigation and capability metadata to drift.

### F6 — Medium: Dependency Cruiser is installed but not enforced in CI

`frontend/package.json:83` includes `dependency-cruiser`, but no package script
invokes it and no GitHub workflow invokes it. `frontend-validation.yml:46-85`
does run lint, typecheck, API checks, tests and builds, but not architecture
validation. Running the configured check from `frontend/` currently exits 88.

The backend architecture checks are present in
`.github/workflows/backend-quality.yml:43-58`, so enforcement is asymmetric.

## Ownership and boundary summary

What is already clear and reusable:

- Request sessions are created per request in `core/db/dependencies.py`.
- Generic cache primitives are in `core/cache.py`; RAG and memory have module
  cache adapters.
- Celery tasks are registered centrally in `workers/tasks.py`.
- OpenAPI is composed from the active route tree and checked against committed
  frontend artifacts.
- The backend import-linter prevents core-to-module and module-to-API imports.

What must be resolved before the target architecture can be treated as true:

1. Make `projects` the boundary reference by removing transport and internal
   cross-module implementation leakage from its application surface.
2. Introduce explicit public contracts for identity/project access, notifications,
   AI/RAG/memory/speech integrations and tool registration; then enforce them.
3. Decide transaction ownership per command and worker workflow, including the
   post-commit point for cache invalidation and external jobs.
4. Move domain cache policy and capability metadata out of generic core seams.
5. Make capability registration, route mounting and frontend availability one
   consistent contract.
6. Correct frontend cycles and composition edges, then run Dependency Cruiser in
   CI with production/test rule scopes made explicit.

## Section 2: investigation of known concerns

This section traces the concerns above through their callers and consumers.
Observed behavior is distinguished from possible impact; no database or live
provider behavior was inferred from a static import edge alone.

### Projects as the reference slice

`ProjectsService` constructs three repositories with the **same** session
(`projects/service.py:33-38`). Project and notification inserts therefore share
the task transaction: `NotificationsRepository.create` only flushes
(`notifications/repository.py:17-40`), and the task service commits or flushes
after inserting notifications (`projects/service.py:167-203,205-261`). This is
useful atomicity, not a nested-transaction defect. The ownership problem is
that the project module knows identity and notification persistence classes.

There is a concrete behavior gap. Task assignment, due-date and status events
call `NotificationsRepository.create` directly (`projects/service.py:388-456`).
`NotificationsService.publish` instead reads preferences, selects channels,
creates a delivery row and commits (`notifications/service.py:69-114`). Project
events therefore create in-app notification rows without delivery rows or the
notification service's locale, deduplication and preference workflow. No
project notification path checks `NOTIFICATIONS_ENABLED`, although that flag
controls the notification router (`core/features.py:187-193`). **Observed:**
disabled notification routes do not stop task writes from creating rows.
**Potential impact:** template users may believe the feature is fully disabled;
delivery processing cannot treat project rows like `publish` rows. The current
`publish` method commits, so calling it directly inside a project command
would also break the shared transaction. A flush-only notification operation
or event consumer is the relevant future seam, with a single transaction owner.

`ProjectsRepository.list_members_with_users` and
`list_tasks_with_assignees` join identity `User` and return ORM tuples
(`projects/repository.py:86-93,123-172`). The service/router then turn those
rows into responses (`projects/service.py:94-104`, `projects/router.py:29-54`).
The joins are efficient read models and do not by themselves bypass access:
the service checks project membership before calling them. The cost is that
identity schema changes propagate into project persistence and response code.
Do not remove the joins merely to remove an import; assign read-model ownership
and expose only the fields needed by callers.

Project commands check membership and owner/editor roles before writes
(`projects/service.py:336-358`), and assignees must be active project members
(`:360-367`). Preserve these checks when changing the boundary. The existing
`projects/permissions.py:12-44` already offers a narrow project-access port to
RAG and memory. Calendar and messaging still construct `ProjectsRepository`
directly (`calendar/service.py:21-35`, `messaging/policies.py:110`,
`messaging/installations.py:395`), showing where the reference is inconsistent.
Calendar's task creation delegates to `ProjectsService.create_task`
(`calendar/service.py:118-146`), which preserves project write rules, but
calendar also reads project tables directly for its combined view (`:48-50`).

`CalendarService.create_item(commit=False)` invalidates the calendar cache
after a flush (`calendar/service.py:75-82,88-113`). Its known HTTP route calls
the default `commit=True` (`calendar/router.py:33`), and the tool call also
uses the default (`calendar/tools.py:155`). Thus the pre-commit invalidation
path is a **latent contract risk**, not a demonstrated production failure.
Likewise, project `commit=False` branches defer invalidation to the caller;
their current call sites should be traced before changing transaction policy.

### Core and API composition

`core/resource_cache.py:12-31,85-98` contains keys and invalidators for
identity, projects and calendar, while its generic model serialization helpers
are used by those services. Only identity, projects and calendar import it;
RAG and memory use their own cache adapters. This is an ownership mismatch,
not evidence of a cache-key collision. A migration must preserve key format
and cross-module invalidation: project changes invalidate both project and
calendar views (`projects/service.py:373-386`).

`core/features.py` puts manifest fields, deployment evaluation, router/factory
paths and `HTTPException` in one registry; `modules/capabilities/__init__.py`
re-exports it. Registry-controlled lazy imports in `api/capabilities.py:33-47`
are allowlisted and preserve optional-router loading. The problem is policy
ownership and inconsistent consumers, not arbitrary request-controlled import.
`build_api_router(config)` mounts routers with `config`, while
`require_ai_module()` and the `/capabilities` response use global `settings`
(`api/router.py:12-16`, `api/capabilities.py:11-26`). An alternate composed
router can therefore advertise or guard AI against a different configuration.
The default global composition uses the same object, so this is a factory/test
and future multiple-app risk rather than a proven default-deployment mismatch.
Integrations routes are mounted unconditionally (`api/router.py:61-62`), while
API-key and webhook operations check their own capability flags; route presence
and operation availability consequently differ by design today.

`scripts/check_architecture.py:119-133` passes only `modules` files to
`dependency_boundary_violations`, so its `relative[0] == "core"` branch at
`:42-45` cannot run in the command's normal execution. Import-linter has a
separate core-to-modules contract, which mitigates that particular gap. Route
selection (`:79-84`) omits most API adapters; the call checker (`:15-23,108-116`)
recognizes only direct `db`/`session` calls to a fixed method list. It misses
the actual `db.refresh` in `messaging/router.py:386`, and `self.db` or aliases.
No focused checker tests were found under `backend/tests`. The current passing
check therefore proves only the rules it actually executes.

### Other modules: same pattern, different ownership

| Area | Evidence and conclusion |
| --- | --- |
| Identity and organizations | Identity's own service/repositories stay within its module (`identity/service.py:16-28`). Organizations is nested under identity; its join to `User` and membership checks (`identity/organizations/repository.py:3,53-69`, `service.py:67-86`) are within that ownership boundary. Identity's auth email helper imports notification jobs (`identity/auth.py:32`), a cross-module implementation dependency. |
| Notifications | Repository flushes and service commits (`notifications/repository.py:17-40`, `service.py:69-114`); this supports standalone commands but offers no transaction-neutral public publish operation for project commands. |
| AI and agents | Agents uses AI repository and ORM internals (`agents/workflow.py:26-27`, `execution_ledger.py:34`). AI's gateway/contracts are more explicit public seams (`notes/service.py:23-24`); the graph's AI/agents reciprocal edges need contract-level ownership, not a blanket ban on orchestration. |
| RAG and memory | Both consume `ProjectAccessPort` for access checks (`rag/ingestion.py:20,86`, `rag/answers.py:12,110`, `memory/service.py:101,157`). Their SQL scopes still import `ProjectMember` (`rag/scope.py:8,47-59`, `memory/management_repository.py:10,13-25`), so project membership remains embedded in persistence. Those predicates are fail-closed and must remain in SQL before pagination if moved. |
| MCP and integrations | MCP imports organization repository, integration service/credential implementation and capability ORM (`mcp/service.py:19-22`); integration service itself owns capability ORM (`integrations/service.py:17`). This is implementation coupling across optional features; feature checks exist in MCP service, so an import edge alone is not proof of unauthorized access. |
| Calendar, notes and meetings | Calendar uses the projects command service for task writes, but direct project repository reads (`calendar/service.py:21-35,48-50`). Notes composes AI, projects and speech and imports their repositories/services (`notes/service.py:23-44`). Meetings is a broader orchestrator spanning agents, AI, identity, projects, RAG and speech (`meetings/service.py:28-80`); its need for coordination is real, while implementation imports make change impact broad. |
| Speech and messaging | Speech deletion reads AI/meeting/note ORM and invokes RAG persistence (`speech/deletion.py:10-15`); messaging uses AI models and project repositories (`messaging/service.py:21`, `policies.py:22,110`). These are lifecycle/authorization integration points, so any seam change must keep cleanup and tenant checks transactional. |

### Frontend enforcement

`.dependency-cruiser.cjs:4-8` calls `shared`, `components/ui`, `lib` and `utils`
the shared layer. Actual `src/components/`, `src/api/` and `src/i18n/` paths are
outside that rule; `LAYOUT` points at nonexistent `src/components/layout/`
while layout primitives live directly in `src/components/`. The rule therefore
cannot enforce the stated shared direction across the actual source tree.
`no-cross-feature-imports` and `no-feature-to-app` do match current production
imports (for example `features/calendar/CalendarPage.tsx` to projects and
`app/routes.ts`), so the rules are not wholly inert. They also scan test files;
`components/ui/Typography.test.tsx` to identity is a test-only edge. The
configured check currently reports 88 violations, but no package script or
frontend CI step runs it. Treat the observed violations as a migration list:
separate legitimate app composition, shared types and test fixtures before
turning the command into a required gate.

## Incremental enforcement update (2026-12-12)

The capability manifest/types cycle was removed by moving capability contracts
to `frontend/src/lib/capabilityTypes.ts`. `src/lib/capabilities.ts` now depends
only on neutral contract types and no longer imports the app composition layer.
Existing imports from `src/app/configuration.ts` remain compatible through type
re-exports. Dependency Cruiser now excludes test files from production-only
shared/app/feature rules while retaining the dedicated production-to-test rule.
The current graph reports 72 remaining production violations; these remain
migration candidates and are not silently allowlisted or treated as passing.
The exact rule/source/target identities are now recorded in
`frontend/architecture-legacy.json`. The local `architecture:check` command and
frontend CI reject new or stale identities while these migrations continue.
