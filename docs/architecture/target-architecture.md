# Target architecture for the fullstack blueprint

Status: target for the refactoring described in `prompt.txt` section 3. The
[audit](architecture-audit.md) records the current checkout; this document
defines the intended boundaries. It does not assert that the current code or
architecture checks already satisfy them.

## Shape and ownership

Keep one deployable FastAPI/React modular monolith, one PostgreSQL schema and
the existing Redis, Celery and optional provider integrations. A vertical
feature slice is the default unit of change. Add a port and adapter only when
an external dependency, cross-module transaction or complex test seam needs
one. Keep simple CRUD in its current router/service/repository layout.

| Kind | Owner and role | Current examples |
| --- | --- | --- |
| Technical foundation | `backend/core` owns session creation, cache clients, queue primitives, security and telemetry mechanisms; it contains no feature policy or module imports. `backend/api` and `backend/workers` are composition and transport entry points. | `core/db`, `core/cache.py`, `api/router.py`, `workers/tasks.py` |
| Platform business capabilities | Own identities, organizations, membership and reusable scope rules. Their authorization results are consumed through public operations. | `modules/identity` including `identity/organizations`, `modules/projects` for project membership |
| Reusable optional capabilities | Own their own data, decisions, provider adapters and feature gates. They declare dependencies in the existing capability registry. | AI, agents, RAG, memory, MCP, speech, notes, meetings, messaging, calendar, notifications, integrations |
| Product or reference domains | Own application-specific entities and workflows; they may consume platform contracts but must not be required by unrelated capabilities. | Project tasks and dashboard examples |
| Client composition | `frontend/src/app` owns providers, route mounting, navigation and capability composition. `features` own their workflows, state and API adapters; shared UI and transport remain below features. | `src/app`, `src/features`, `src/components`, `src/api`, `src/lib` |

Projects currently combines `Project`/`ProjectMember` scope and `ProjectTask`
reference behavior in one gated module. RAG, calendar and meetings declare a
dependency on `projects`; memory and other features also use project scope.
Keep that dependency working during migration. The long-term boundary is a
small project-scope contract for membership and access, separate in purpose
from task CRUD. Extract tasks into another module only if removal or product
customization needs it, with a compatible migration for routes, data and
capability dependencies. Do not equate disabling task UI with disabling
project-scoped authorization.

## Backend dependency direction

```text
HTTP routes / worker entry points / application composition
                 -> public feature operations and contracts
                 -> feature use cases and business rules
                 -> repositories and provider adapters
                 -> core technical primitives
```

- `api` mounts enabled routers and translates application outcomes into the
  existing HTTP contract. `workers` invokes public job/use-case entry points.
  Both may wire concrete implementations at composition boundaries.
- A module's service owns its use case and authorization decision; its
  repository owns SQL and ORM mapping. Domain rules depend on neither FastAPI,
  Celery, Redis, provider SDKs nor HTTP status codes. Use typed application
  errors when a use case needs to serve multiple transports, and translate
  them at the route or worker boundary.
- A consumer imports another module's documented public contract, facade or
  typed DTO. It does not import that module's internal repository, service,
  ORM model, router, provider or private helper. Expose only operations that
  real consumers need; keep implementation wiring in a composition root or
  the owning public facade. Cross-module contracts belong to the owning
  module, not a generic shared package.
- `core` does not know business modules. Feature-specific cache keys,
  invalidation and capability policy belong to the owning feature or to
  application composition. The existing capability registry remains the
  single source of capability definitions; moving its ownership must not
  create a second registry.
- SQL joins and foreign keys across modules may remain when they enforce
  integrity or produce efficient, authorized read models. Record the owner and
  purpose of each exception. Keep tenant predicates in SQL before limits and
  return stable read DTOs rather than foreign ORM objects through public
  interfaces.
- Use direct in-process calls for straightforward synchronous coordination.
  Use the existing outbox/events mechanism for workflows that need durable
  asynchronous delivery. Do not add a broker, CQRS layer or distributed
  transaction to satisfy an import rule.

The earlier [core consolidation decision](core-decisions.md) retained
`core/resource_cache.py` as it existed then. This target changes the eventual
owner of its domain-specific keys and invalidators; the generic cache client
and serialization helpers can stay in core. Move those policies only with
their callers and cache compatibility checks.

For project task commands, preserve the current shared-session atomicity:
task and notification records must commit or roll back together. The target
public notification operation must be able to participate in the caller's
transaction without committing it. A feature's standalone command may own
its transaction; a nested operation must not. Cache invalidation and external
dispatch occur after the owning commit, with idempotent retry behavior where
needed. This is an ownership contract, not a requirement for a new unit-of-work
framework. Project membership, editor/owner checks and active assignee checks
remain server-side.

## Capability boundary

The existing registry describes inclusion and deployment dependencies. The
target keeps five decisions separate:

1. **Build included:** code and dependencies are packaged.
2. **Deployment enabled:** the configured deployment mounts the route and
   starts the relevant jobs/providers.
3. **Runtime enabled:** a runtime gate permits this operation now.
4. **Configured and operational:** required credentials and services are
   ready; this may change without changing build inclusion.
5. **Authorized:** the current user or tenant may access this resource.

The server is authoritative for the last four. The frontend uses availability
for navigation and fetch behavior, never as authorization. Disabled optional
capabilities do not initialize providers or run jobs; declaration of a
dependency must cover routes, worker entry points and AI tool registration.
`build_api_router` and its request-time guards must evaluate the same
composition-bound settings. Disabling a capability does not remove its code,
dependencies or database schema from the build. Validate registry dependencies
and cycles before relying on them for startup or generated API contracts.

## Frontend dependency direction

```text
app (providers, route table, navigation, capability gates)
  -> features (pages, workflows, query state, feature API adapters)
  -> shared UI / shared client infrastructure / generated API types
```

`src/components` owns reusable UI primitives and layout pieces and does not
import business features. `src/api` owns authenticated transport and shared
client mechanics; feature-specific request wrappers, query keys, validation
and server state remain with their feature. `src/lib` and `src/i18n` contain
generic utilities and localization, with no dependency on app or feature
implementations. `src/app` composes cross-feature screens and injects
callbacks or stable public view contracts where a feature needs another
feature. Stable path builders may live in a small lower-level route contract;
the app owns the route table and navigation metadata. Features do not import
app configuration or another feature's internals.

Keep generated OpenAPI types and the authenticated transport as the backend
contract seam. The backend owns validation, business rules and authorization;
the frontend owns presentation and request state. Preserve CSRF handling,
identity-scoped query cache isolation, lazy routes and existing bundle
boundaries. Frontend capability checks must agree with server availability
before mounting or fetching protected feature data. Dependency Cruiser should
cover actual shared paths, distinguish production imports from test fixtures
and run as a gate once existing violations are migrated.

## Minimum contract for every business module

Record these items near the module's public entry point or in its module
documentation. The form may be a short module comment or a focused document;
do not create a file solely to satisfy this list.

1. **Responsibility and data owner:** the business behavior and tables it
   controls, including retention and tenant scope.
2. **Public surface:** the smallest callable operations and typed values
   needed by actual consumers, with auth, error and transaction semantics.
   An unconsumed module needs no extra `public.py`.
3. **Allowed dependencies:** technical primitives, required platform
   contracts and optional capability contracts, with documented persistence
   joins or foreign keys when necessary.
4. **Internal boundary:** repositories, ORM entities, provider details,
   routers and private helpers stay behind the public surface.
5. **Capability requirements:** registry identifier, dependencies and gates
   for HTTP, UI, jobs, tools and provider startup where applicable.
6. **Proof:** focused tests for business rules, authorization/tenant isolation,
   public contracts and failure/rollback paths proportionate to the module.

The projects module should become the first complete example: an explicit
project-access contract, a transaction-neutral notification interaction,
read models that do not export identity ORM instances, thin HTTP translation,
and tests for status codes, tenancy and atomic writes. Existing
`projects/permissions.py` is a useful starting seam but still returns a
`Project` ORM entity; that detail is not part of the target public contract.

## Package shapes

Both examples are options, not migrations or required scaffolding:

```text
modules/<simple_feature>/        modules/<complex_feature>/
  router.py                        public.py
  service.py                       contracts.py
  repository.py                    domain/
  models.py                        application/
  schemas.py                       infrastructure/
  policies.py                      presentation/
  public.py  # only if consumed
```

Prefer the existing names and a cohesive simple slice. Split a complex
feature by domain/application/infrastructure/presentation only when distinct
ownership or dependencies make the split useful. Do not create empty packages,
pass-through layers or one-off abstractions to make an import graph look clean.

## Module boundary migration progress

The first staged implementation applies to the outbound imports of the
`projects` module. Project commands use `identity/public.py` for active user
lookup and immutable user summaries, and `notifications/public.py` for an
in-app row written in the caller's transaction. Project repository joins to
identity `User` remain for member/assignee read models, but the repository now
returns user summaries. The project router converts its authenticated identity
row at the HTTP boundary; project tools resolve a user summary through the
identity public interface. The existing notification row behavior is preserved:
delivery rows, preferences and the disabled-notifications policy remain a
separate capability/transaction migration.

`scripts/check_architecture.py` now rejects new internal cross-module imports
from any project source file. Its allowlist is scoped to the exact public
interfaces and deliberate persistence/auth/tool seams described in
`backend/ARCHITECTURE.md`. Positive and negative fixtures cover absolute,
relative, aliased and type-only imports. The checker already runs in backend
CI. The broader import-linter contracts remain in place.

Project service and access failures now use typed application errors. The API
maps these to the same status, detail and problem response shape as before.
AI context, approvals, agent workflow, notes and meetings callers handle the
new error type where they previously caught HTTP errors. The architecture
checker prevents FastAPI and Starlette imports in project service, access and
error modules. Project service read results still use some API schema types;
move response shaping to adapters when those use cases are next revised.

The remaining backend migration is substantial. A baseline scan found 321
cross-module import statements across production module files, including 82
imports of another module's `models`, 26 of `service` and 21 of `repository`.
These are import statements, not automatically 321 defects. Migrate and add
the same focused gate in this order:

1. Replace project `service`/`repository` imports in calendar, messaging,
   notes, meetings and AI with narrow project operations. Preserve SQL-level
   tenant filters and the calendar read model; do not move them to Python-side
   filtering after pagination.
2. Provide an identity authentication context for route adapters that does
   not force unrelated modules to depend on identity ORM types. Keep active
   user, authorization and tenant checks at trusted server boundaries.
3. Address other direct persistence imports in agents/AI, RAG/memory,
   speech/notes/meetings, MCP/integrations and admin/capabilities one use case
   at a time. Document any necessary joins by exact source, target and
   authorization predicate before gating each slice.
4. Finish the general architecture rules for re-exports, relevant dynamic
   imports and runtime capability behavior in the enforcement stage. Keep
   existing module and public API contracts operational during each migration.

This is a scoped gate, not a claim that every backend module already meets the
target. Do not add a blanket exception for the remaining imports to make a
repository-wide rule pass.
