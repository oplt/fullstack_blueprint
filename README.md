# Fullstack Blueprint

A production-ready FastAPI and React GitHub template for building a single fullstack application. Clone it, rename it, and customize its existing modules in place. The template includes authentication, organizations, projects, task management, administration, notifications, billing, integrations, and optional AI, agents, RAG, memory, and calendar features.

The backend uses Pydantic Settings, async SQLAlchemy, PostgreSQL with pgvector, Alembic, Redis, and Celery. The frontend uses React 19, TypeScript 5.9, Vite 8, Tailwind CSS v4 with Base UI/shadcn-compatible primitives, a canonical CSS-variable design system, React Router, TanStack Query, React Hook Form, and Zod. Vitest 5, Playwright, Ruff, and pytest cover development and validation.

## Create an application from the template

In GitHub, select **Use this template**, create your application repository, and clone that new repository. Alternatively, clone this repository directly and replace its `origin` remote.

Use Python 3.12–3.14, uv 0.13.9+, Node.js 22.19+ or 24, npm, Make, and Docker Compose v2. CI uses Python 3.14 and Node 22.19. Backend type-checking targets the minimum supported Python 3.12.

From your fresh application clone, run:

```sh
git clone git@github.com:<your-account>/<your-application>.git
cd <your-application>
cp -n backend/.env.example backend/.env
cp -n frontend/.env.example frontend/.env
cp -n infra/.env.example infra/.env
make setup
make infra ACTION=up
make db ACTION=migrate MIGRATE_CONFIRM=1
make dev
```

Before sharing or deploying the application, replace the example secrets and review the URLs, origins, cookie settings, database URL, Redis URL, email provider, storage provider, and optional integrations in the three `.env` files. Set `APP_NAME` and the platform branding settings for your product.

Open the frontend at `http://localhost:5173`, API docs at `http://localhost:8000/docs`, and readiness at `http://localhost:8000/health/ready`. Register and sign in from the frontend. For a development administrator, set a unique `ADMIN_SIGNUP_INVITE_CODE` in `backend/.env`, restart the API, and enter the code when registering. Keep the invite code out of client configuration and remove it when provisioning is done.

`make setup` runs `uv sync --locked --all-extras` under `backend/` and `npm ci` under `frontend/`. To select a specific interpreter, run `cd backend && uv sync --locked --python 3.13`. The uv lockfile is authoritative. `make backend-lock` regenerates the lock and exports the core production requirements.

## Database and infrastructure

Compose starts PostgreSQL and Redis with health checks and project-scoped volumes. `make infra ACTION=down` stops the stack and keeps its volumes. Change host ports in `infra/.env` and match them in `backend/.env` when running multiple clones. `make dev BACKEND_PORT=8001 FRONTEND_PORT=5174` changes application ports. Update `FRONTEND_URL` for verification and reset links.

With existing PostgreSQL and Redis services, set the connection URLs and run `make db ACTION=migrate MIGRATE_CONFIRM=1` followed by `make dev`. Development startup includes separate general, speech, meeting speech, and meeting analysis Celery workers plus Beat. Use `DEV_WORKER_MODE=shared make dev` on memory-constrained machines. The server must ship pgvector. On a new database, either provision the extension as a database administrator or give the migration role permission to create it. The baseline migration includes a typed vector column, cosine HNSW, and full-text indexing even with RAG disabled.

```sh
cd backend
.venv/bin/alembic upgrade head
.venv/bin/alembic current
.venv/bin/alembic heads
.venv/bin/alembic check
```

The baseline starts a new schema. To carry data from an earlier application, provision a separate database, map retained entities and foreign keys, and validate the transfer before switching over. Keep the original database and its migration history intact.


## Production deployment

Build the backend image and the static frontend from the locked dependencies:

```sh
docker build -f infra/backend.Dockerfile -t <registry>/<your-application>:<tag> .
cd frontend
npm ci
npm run build
```

Push the backend image to your registry and deploy the same immutable image for the API, migrations, and Celery worker. Run `cd /app/backend && alembic upgrade head` as a one-off migration job before rolling out the API. The image starts the API by default; run `python -m backend.workers.run_worker` as the worker command. Serve `frontend/dist` with SPA history fallback and proxy `/api` to the backend on the same HTTPS origin.

Compose's `worker` profile starts separate general, speech, meeting speech, and meeting analysis pools; `worker-all` starts the previous single pool. Start only one of these Compose profiles. Outside Compose, run one process per `--profile general`, `--profile speech`, `--profile meeting-speech`, and `--profile meeting-analysis`, or use the default `all` profile for a single pool. Dedicated pools default to concurrency 1. Set `CELERY_WORKER_INSTANCE_COUNT` to the actual process count (Compose defaults to 4), give multiple workers with the same profile distinct `--hostname` values, and increase `--concurrency` only after checking queue delay, task duration, and worker memory for the chosen model and device.

Supply production settings at runtime rather than baking secrets into either artifact. Use managed or durable PostgreSQL, Redis, and object storage; back up the database before migrations; enable secure cookies; rotate the JWT secret; set explicit HTTPS origins; and configure trusted proxies only for actual proxy addresses. Cookie names must agree with the frontend CSRF setting. Set `WEBHOOK_ALLOWED_HOSTS` to the exact trusted destinations for production webhook delivery and enforce outbound network policy. Validate the Compose model used for local and self-hosted deployments with `docker compose -f infra/docker-compose.yml --profile '*' config`.

For a deployment with a read-only home directory, export a writable `MEM0_DIR` in the process environment before starting the API or worker. Set `MEM0_TELEMETRY=false` there to disable SDK telemetry.

## Operational logs

Local runs using `backend/.env.example` write to `backend/logs/logs.txt` and the console. The active file holds the current UTC day's events. On the first event after midnight, the completed day's nonempty file becomes `logs_YYYY-MM-DD.txt`; a custom `LOG_FILE_PATH` uses the same stem and suffix. `LOG_RETENTION_DAYS` defaults to 14 UTC calendar days including today. Older legacy `logs.txt.YYYY-MM-DD` archives are pruned on the same schedule without renaming them. Records arriving late go into the file for the day they reach the sink; their UTC event timestamp remains unchanged. A clock rollback leaves the active file in place and emits `logging_clock_skew` to stderr. Set `LOG_TO_FILE=false` to disable file output, and choose `LOG_FORMAT=text` or `json` for both sinks.

File writes and rotation use a shared advisory lock (`logs.txt.lock`) on a local Linux filesystem. Every API and worker process writing one path must see the same local directory and lock file and use the same file owner; opened log files are restricted to owner access. This does not guarantee crash-proof exactly-once delivery or safe locking on network filesystems. Containers default to JSON stdout with `LOG_TO_FILE=false`; use the deployment's stdout collector for multi-host operation. For durable files on one host, set `LOG_TO_FILE=true`, set `LOG_FILE_PATH` to an absolute path in a restricted writable persistent bind mount shared by those processes, and give all processes access to the same lock file. Do not mount that directory into the static frontend. The Docker build excludes `backend/logs/`, and Git ignores log directories. Monitor the volume's free space because daily files have no size cap.

File write or rotation failures emit a bounded `logging_sink_degraded` notice to stderr and retry on the next event; recovery emits `logging_sink_recovered`. Cleanup failures emit `logging_cleanup_failed` and retry the next UTC day. Console failures emit a bounded `logging_console_degraded` notice without record content. Diagnostic logging never fails a request or job. To inspect local logs, use `tail -f backend/logs/logs.txt`; for JSON logs, `jq 'select(.event == "request_complete" or .correlation_id == "req-123")' backend/logs/logs.txt` filters safe event fields. Browser-only errors remain in client handling because there is no authenticated frontend telemetry ingestion endpoint.

A safe JSON event looks like `{"event":"request_complete","service":"api","correlation_id":"req-123","method":"GET","route":"/health/ready","status":200,"duration_ms":4.2}`. The actual record also includes a UTC millisecond timestamp, level, logger, process ID, message and outcome.

## Validate

```sh
make check
make test
make coverage
make security-audit
cd frontend
npm run audit
npm run build
npm run storybook:build
npm run perf:check
npm run pwa:check
npm run api:check
npx playwright install chromium
npm run test:e2e -- --project=chromium
```

Run browser tests against disposable services. Enable `E2E_RELAX_RATE_LIMITS=true` on a test backend for repeated runs. Supply `E2E_BASE_URL` and `E2E_API_URL` for nondefault ports. The provisioned specs use `E2E_TEST_EMAIL` / `E2E_TEST_PASSWORD` and `E2E_ADMIN_EMAIL` / `E2E_ADMIN_PASSWORD`. Set `E2E_AI_RAG=1` to include storage-backed AI and RAG tests. Set `BLUEPRINT_TEST_API_URL=http://localhost:8000/api/v1` for backend live project tests. Those tests create disposable users and projects.

Coverage policy: the backend gate enforces a 50% application statement floor (the current measured baseline) from `coverage.xml` and reports branch coverage separately; test, migration and script files are omitted. The statement floor and the 80% branch floor are staged targets toward 80%: local and CI runs report branch coverage, and `make release` enforces it through `--branch-fail-under 0.8`. Frontend unit coverage enforces the current 65% line/statement and 55% branch/function baselines, tracking toward the 80% target.

Formatting uses the pinned local Prettier dependency, not a global install: run `cd frontend && npm run format` to write and `npm run format:check` to verify. Generated OpenAPI artifacts, build output and lockfiles are excluded.

## Customize the template

- `backend/api` composes routes, middleware, and dependencies. `backend/core`, `backend/db`, and `backend/lib` provide shared infrastructure. Business and platform modules live in `backend/modules`, worker entry points in `backend/workers`, and database migrations in `backend/alembic`.
- Use `backend/modules/projects` and the project task CRUD flow as the reference. Define SQLAlchemy models, schemas, repository, service, authorization, and router. Register models in `backend/alembic/env.py`, register the router under `backend/api/router.py`, and create an Alembic revision.
- Add frontend API methods under `frontend/src/api`, query keys under `frontend/src/config`, and frontend feature components and hooks under `frontend/src/features`. Use a lazy page route, semantic design tokens, shared primitives, and shared loading/error/empty states. The reusable workflows in [frontend Agent Skills](docs/frontend/AGENT_SKILLS.md) are the preferred starting point for feature work.
- Projects are also a tenancy boundary for optional integrations. To remove only the reference task feature, remove task routes and task UI, remove the calendar task integration, and add a follow-up migration if you intend to remove task storage. Preserve projects and memberships if AI, RAG, or memory still uses project scope.
- Rename the app with `APP_NAME`, the platform branding setting for existing instances, and the browser and PWA titles in `frontend/index.html` and `frontend/vite.config.ts`. Update Compose defaults, package metadata, cookie names, and the telemetry service name when appropriate.
- Keep this repository marked as a GitHub **Template repository** so each application starts with independent history and configuration.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| API fails during startup | Check PostgreSQL and Redis readiness, `backend/.env`, and the Alembic revision. |
| Migration cannot find `vector` | Use a pgvector-enabled server and confirm that the migration role can create the extension if it is absent. |
| Browser receives CSRF errors | Check frontend and backend cookie names, cookie domain, frontend origin, and HTTPS setting. Avoid mixing `localhost` and `127.0.0.1` in browser URLs. |
| No email arrives | Check SMTP settings, worker mode, and Mailpit when using its profile. |
| Documents stay queued | Check worker logs, queue wiring, object storage, and embedding provider configuration. |

See [DESIGN.md](DESIGN.md), [CONTRIBUTING.md](CONTRIBUTING.md), and [AGENTS.md](AGENTS.md).

This repository was derived from [oplt/text_analysis](https://github.com/oplt/text_analysis).
