# Backend architecture rules

The backend is a modular monolith. HTTP adapters compose use cases; business
modules own domain behavior; core owns shared technical infrastructure.
The cross-stack [target architecture](../docs/architecture/target-architecture.md)
defines the intended module contracts and ownership. This file describes the
current backend rules; target boundaries are migrated and enforced in stages.

## Naming

Use `router.py`, `service.py`, `repository.py`, `models.py`, `schemas.py`,
`policies.py`, `permissions.py`, and `jobs.py` only when the file has that
single responsibility. Python files and functions use `snake_case`.

`base_service.py` and `providers/common.py` are retained exceptions: the
former contains the shared AI service contract and the latter contains shared
provider behavior. They must not become general-purpose dumping grounds.

## Dependency direction

- Routers call services and public module interfaces.
- Services coordinate repositories and business rules.
- Repositories own persistence operations.
- Business modules may depend on `backend.core`.
- Workers call public services or task entry points.
- Core must not import business modules.
- Repositories must not import routers.
- Infrastructure must not import application layers.
- Production code must not import tests or offline evaluation runners.

Composition roots such as `backend.api.main`, `backend.api.router`, migrations, and
worker registration may wire modules explicitly. Cross-module private
repositories remain prohibited; expose a service or public port instead.

The architecture checker now enforces explicit cross-module import seams for
the entire `projects` slice, including newly added project files. Its exact
allowances are in `scripts/check_architecture.py`: the identity `User` join in
`projects/repository.py` for member and assignee read models, identity auth
types/dependency in the project router, agent tool contracts in project tools,
and the identity/notification public interfaces used by project commands.
The join stays in persistence and returns a user summary to application code.
Other modules are still being migrated; see the target architecture's
[migration progress](../docs/architecture/target-architecture.md#module-boundary-migration-progress).

Project use cases and project access checks raise typed `ProjectError` values.
`api/project_errors.py` translates them to the existing HTTP problem responses
at the API boundary. Project services and access checks must not import FastAPI
or Starlette; `scripts/check_architecture.py` enforces this rule. Other modules
still contain transport-aware service code and are migrated by use case.

Shared telemetry and health probes live in `core/observability`. The API owns the
authenticated observability routes and OpenAPI construction. See the
[core migration decisions](../docs/architecture/core-decisions.md).

## Review thresholds

Prefer source paths of four levels or fewer and ordinary modules of 5–15
implementation files. Review folders with only one or two files, files over
approximately 600 lines, and functions over approximately 50–70 lines.
These are review signals, not automatic failures.

## Checks

Run the existing checks from `backend/`:

```text
backend/.venv/bin/python scripts/check_architecture.py
backend/.venv/bin/lint-imports pyproject.toml --no-cache
```

The route checker reports direct persistence in routers and the import-linter
enforces package-level contracts. Both are required for new architecture work.
