# Project Agent Instructions

## Architecture

- This repository is a reusable modular FastAPI/React monolith.
- Preserve optional AI, agents, RAG, memory and calendar capabilities and their feature gates across API, UI, routes and background operations.
- Use `backend/modules/projects` and the task CRUD flow as references for new domain features.
- The backend owns business rules, authorization and API contracts. Projects and memberships define tenancy boundaries.
- Preserve the reusable template structure and supported deployment configurations.
- Reuse existing patterns, dependencies and infrastructure. Do not introduce competing frameworks, persistence layers or services without a concrete need.

## Scope and Execution

- Read `backend/AGENTS.md` only for backend work and `frontend/AGENTS.md` only for frontend work; apply both for cross-stack changes.
- Follow applicable nested instructions. The global validation policy below applies throughout the repository; nested guidance defines domain-specific checks.
- Inspect affected files, relevant dependencies, callers and tests first. Expand investigation only when the task or discovered dependencies justify it.
- Read architecture documents, manifests, lockfiles and CI configuration only when relevant.
- Implement the smallest cohesive change that satisfies the request. Avoid unrelated refactoring, dependency upgrades and speculative abstractions.
- Preserve existing user changes. Do not commit, push or wait for CI unless requested or necessary for the explicitly requested workflow.

## Global Validation Policy

**Use direct, change-based validation by default. Do not use Makefile commands for routine AI-assisted development.**

1. Identify files changed by the task, affected behavior and relevant dependencies.
2. Run the smallest sufficient set of existing tests. Prefer individual test files or cases; expand to the affected module when needed.
3. Add or update focused regression tests for changed behavior and bug fixes when appropriate. For shared code, include affected consumers and cross-module boundaries.
4. Run relevant lint and formatting checks against changed files. Run type, contract, architecture, integration and security checks when their respective boundaries are affected.
5. If impact cannot be determined reliably, expand to the relevant test cohort. Never silently skip necessary validation.
6. Fix failures caused by the task and rerun checks invalidated by subsequent changes. Report unrelated pre-existing failures without expanding scope unless requested.
7. Stop when the requested work is complete and sufficiently validated.

### Select Checks by Change Type

| Change | Validation |
| --- | --- |
| Documentation or comments only | No application tests unless executable examples or configuration are affected. |
| Isolated backend logic | Focused pytest, changed-file Ruff checks. |
| Isolated frontend logic | Focused Vitest, changed-file ESLint and formatting checks. |
| Shared code or interfaces | Affected consumer tests and relevant type checks. |
| UI, layout or theme | Relevant component tests, design checks and browser/accessibility checks as warranted. |
| API contract | Relevant contract tests, generated API synchronization and affected consumer checks. |
| Database schema or persistence | Relevant migration or integration tests against disposable services. |
| Authentication, authorization or tenancy | Relevant security and integration regression tests. |
| AI, agents, RAG or memory | Affected deterministic tests; relevant quality or adversarial evaluations when behavior changes. |
| Infrastructure, dependencies or performance | Relevant build, dependency, security or performance checks. |

### Direct Commands

Use existing installed tools. Examples from the repository root:

- Backend tests: `backend/.venv/bin/python -m pytest -c backend/pyproject.toml <test-path>`
- Python lint: `backend/.venv/bin/ruff check <changed-python-files>`
- Python formatting: `backend/.venv/bin/ruff format --check <changed-python-files>`
- Frontend tests: `cd frontend && npm test -- <test-path>`
- Frontend lint: `cd frontend && ./node_modules/.bin/eslint <changed-files>`
- Frontend formatting: `cd frontend && ./node_modules/.bin/prettier --check <changed-files>`

Paths must be selected for the actual change. Do not omit a required path filter or substitute an unfiltered full-suite command.

### Expensive Operations

- Do not automatically run `make setup`, `make check`, `make test`, `make test-backend`, `make test-frontend`, `make build` or `make release`. Makefile commands are intended for environment management, comprehensive validation and release operations.
- Do not run full test suites, production or Storybook builds, repository-wide scans, coverage reports, E2E suites, benchmarks or live provider evaluations for isolated changes.
- Expand to comprehensive validation only for explicit requests, release preparation or changes whose risk or breadth genuinely requires it. Prefer direct tools even then, unless an aggregate Makefile operation is appropriate.
- Leave routine full regression and release gates to CI or the designated release process. Do not weaken, bypass or remove them to accelerate development.
- Reuse existing environments, dependencies and services. Do not reinstall dependencies, install browsers or start infrastructure unless necessary.

## Contracts and Dependencies

- Keep backend schemas and frontend API consumers synchronized.
- When the OpenAPI contract changes, run from `frontend/`:
  - `npm run api:generate:all`
  - `npm run api:check`
- Do not regenerate API artifacts for unrelated changes or manually edit generated artifacts.
- Use uv and npm with their existing lockfiles. Synchronize backend dependency exports when dependencies change.

## Data and Infrastructure

- Preserve existing data, migration history and development environments.
- Never reset databases or remove Docker volumes without explicit authorization.
- Use disposable PostgreSQL/pgvector and supporting services for migration and integration tests.
- Do not start PostgreSQL, Redis, Celery or Docker for checks that do not require them.
- Preserve authentication, authorization, tenant isolation, feature gates and other production safeguards.

## Completion

- Summarize the implemented changes, checks executed and their actual results.
- State relevant checks not run, blockers and remaining risks.
- Never claim unexecuted or skipped tests passed.
- Do not perform additional audits, cleanup or validation after completion unless required by the task.
