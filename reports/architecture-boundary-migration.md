# Architecture boundary migration status

Starting revision: `2eb90b2` (2026-12-12). The working tree already contained
uncommitted frontend architecture edits. This batch preserved those edits.

## Baseline and ownership

The existing [architecture audit](../docs/architecture/architecture-audit.md)
maps backend modules, frontend features, composition roots, workers and shared
infrastructure. Backend modules own business rules and persistence; `backend/core`
owns technical primitives; `backend/api` and `backend/workers` compose them.
Frontend `src/app` composes `src/features`, while shared UI and `src/lib` are
lower-level interfaces.

Baseline commands on this checkout:

| Check | Result |
| --- | --- |
| `backend/.venv/bin/python backend/scripts/check_architecture.py` | Passed; 29 route adapters, projects boundary only |
| `backend/.venv/bin/lint-imports --config .importlinter --no-cache` | Passed; 4 contracts kept, 0 broken |
| `cd frontend && ./node_modules/.bin/depcruise --config .dependency-cruiser.cjs src --output-type err` | 72 production errors after the previous cycle and test-rule fixes; 518 modules, 2396 dependencies |

Before those previous fixes, Dependency Cruiser reported 89 errors. Rule
coverage changed when test-only edges were excluded, so 89 and 72 are not an
equivalent before/after comparison. The present baseline and ratchet both use
the same configuration and record 72 exact violation identities.

## Implemented batch

`frontend/src/lib/capabilityTypes.ts` owns neutral capability types;
`src/lib/capabilities.ts` no longer imports app configuration. This removes the
confirmed `lib/capabilities.ts` ↔ `app/configuration.ts` cycle. The app preserves
type re-exports for existing callers. The changed interface adds no runtime
request, database query or eager import.

`frontend/architecture-legacy.json` records every remaining rule/source/target
edge. `scripts/check-architecture.mjs` rejects new identities, changed rules,
duplicate identities and stale entries. `scripts/check-architecture.test.mjs`
tests accepted edges, newly introduced edges and stale entries. The npm
`architecture:check` and `architecture:test` commands run in frontend CI and
the Makefile static and architecture targets. Existing backend CI already runs
Import Linter and the custom checker.

The 72 residual edges are listed individually in
`frontend/architecture-legacy.json`: 46 cross-feature imports and 26
feature-to-app imports. They remain migration work, not approved interfaces.
Typical causes are feature pages importing app route helpers and feature code
importing another feature's hooks or request wrappers. The next batch should
move stable route contracts below features and compose cross-feature UI in app,
without moving business logic into shared code.

## Validation and incomplete work

Backend checker and Import Linter passed. Frontend typecheck, changed-file
ESLint and Prettier passed. Focused capability and route tests passed (16 tests).
Architecture ratchet unit tests passed (3 tests); the live ratchet passed with
72 exact edges. No public API or generated OpenAPI contract changed. Full
integration, security, browser and release checks were not run for this batch.

## Backend enforcement and migration

The checker now scans absolute and relative static imports in all production
business modules, including nested packages and type-checking blocks. Each
entry in `backend/scripts/module-imports.legacy` identifies the consumer file
and imported target. Of 445 initial edges outside the approved interfaces,
439 remain. The consuming module owns each entry. Remove the entry when that
consumer moves to a reviewed interface. CI rejects a new identity, a stale
entry, and duplicate entries. Changes to the inventory itself require review.
The inventory includes legitimate DTOs as well as ORM and worker dependencies.
Individual business justifications and migrations remain open, particularly in
memory provenance, speech deletion and optional job dispatch. Static analysis
does not resolve runtime registry strings, reflection or attribute lookups.

* The capability registry lives in `modules/capabilities/registry.py` and
  validates dependency cycles during construction. Core observability owns the
  shared Redis worker heartbeat implementation. Import Linter prohibits core
  dependencies on modules, API and worker composition.
* Identity, projects and calendar own their cache keys and invalidation
  operations. The project write service calls calendar's user-specific cache
  invalidator after the existing commit. Key formats and call order are preserved.
* Memory and messaging ask projects for a boolean membership decision. The
  same authorized repository query executes once and its ORM row stays local.
* Events owns the evaluation outbox write and delivery-state read operations.
  The caller owns the transaction. AI recovery retains one documented SQL join
  to the outbox table to filter and limit eligible rows before locking them.
* Messaging webhook provisioning owns the rotation, provisioning and refresh
  sequence. The router checks expected generation and maps the refreshed
  installation to the same response. The route checker now detects refresh,
  add_all and scalars through typed parameters and simple local assignments.
* Tests exercise new module imports, public re-exports, session aliases and
  capability cycles. Public operation modules explicitly declare local exports.

Focused architecture, memory, project and tenant tests passed (151). Eight
evaluation outbox and recovery tests passed against migrated disposable
PostgreSQL. The messaging integration run passed 15 tests before the WhatsApp
multi-number callback test failed (one accepted partition, expected two).
The same case failed on an isolated copy of the starting revision. No change
to that callback was made. Frontend shared directory coverage remains open.

Status: backend enforcement **PARTIAL**; frontend enforcement **PARTIAL**;
target architecture migration **PARTIAL**; CI integration **PASS**;
affected behavior validation **PARTIAL**.
