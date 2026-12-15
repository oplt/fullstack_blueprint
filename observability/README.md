# Local observability

The core development workflow uses application logs and health endpoints. `make dev` also starts Prometheus, Grafana, and Tempo when metrics and tracing are needed. Start with the configurations in this directory and adjust host ports or storage paths for your installation.

## Application logs

API, Celery, and messaging workers use the same Python logging setup. Operational
logs do not require `OBSERVABILITY_ENABLED` or an OTLP collector. For container
output, keep the existing defaults:

```dotenv
LOG_TO_CONSOLE=true
LOG_TO_FILE=false
LOG_LEVEL=INFO
LOG_FORMAT=json
```

Console records go to stderr, which Docker collects. `LOG_FORMAT=text` provides
readable UTC output locally; production requires JSON. For optional local file
output, set `LOG_TO_FILE=true`. Relative `LOG_FILE_PATH` values resolve under
`backend/` (default: `backend/logs/logs.txt`), with daily UTC rotation and
`LOG_RETENTION_DAYS` retention. An unavailable file sink falls back to the console.
Restart the process after changing logging settings. Keep container file logging
disabled; a rotating file is not a shared sink for multiple worker processes.

Use the existing development entrypoint (`DEV_WORKER=1 make dev`) with your usual
configured local services. For an existing Compose deployment, follow records with:

```sh
docker compose --project-directory . -f infra/docker-compose.yml --env-file infra/.env --profile app --profile worker logs -f api worker
```

Make a normal request with `X-Request-ID: smoke-request-1`, for example:

Find `event=request_complete` and `correlation_id=smoke-request-1` in the output;
the response returns that ID in `X-Request-ID` and `X-Correlation-ID`. IDs accept
1–128 ASCII letters, digits, dots, underscores or hyphens, starting with a letter
or digit. Invalid IDs are replaced. Request logs contain route templates and omit
query strings and bodies. Successful health probes and metrics scrapes are DEBUG.

Request IDs propagate through background publication and Celery headers into task
execution and the worker async runtime. Celery records include `job_retry`
(WARNING), `job_failed` (ERROR), and `job_complete` (INFO, or WARNING when slow),
with task IDs and available duration/retry fields. Eager development jobs use
`eager_job_complete` and `eager_job_failed`. Independent messaging jobs use their
existing job ID as correlation context, including failure callbacks; the queue
does not persist the original HTTP request ID. Follow those records by job ID.

Provider retries are WARNING; exhausted provider failures are ERROR. Busy/open
circuits are WARNING and expected invalid requests are DEBUG. Normal provider
completion is DEBUG, slow completion is WARNING, and cancellation is INFO.
Provider records omit prompts, model output and model names. Requests cancelled
before response headers have no HTTP status in the record. Trace/span IDs appear
when an OpenTelemetry span is active; logging does not create another trace system.

Exceptions retain type and frame locations without source lines, local variables
or exception payload text. Startup/shutdown failures are owned by
`application_lifecycle_failed`; Uvicorn's preformatted traceback is replaced with
`asgi_lifespan_failed` so it cannot bypass redaction. Avoid passing payloads to
loggers even at DEBUG. Dictionary arguments are masked and fields are bounded.

Persistent audit records remain transaction-bound database entries, available
only to administrators at `/api/v1/admin/audit-logs` (100 most recent entries).
They are separate from operational output. The observability UI exposes health
and links to configured tools; it is not an operational log database or viewer.

The focused smoke test below uses synthetic data and an in-memory Celery broker;
it verifies API/worker console and file output, retries, terminal failure,
correlation, redaction, and startup failure without starting infrastructure:

```sh
backend/.venv/bin/python -m pytest -c backend/pyproject.toml backend/tests/unit/observability/test_log_sinks.py -q
```

## Optional metrics and tracing

- Prometheus scrapes `http://localhost:8000/metrics` using `prometheus/prometheus.yml`.
- Tempo reads `tempo/tempo.yml` and accepts local OTLP HTTP on port 4318 and gRPC on port 4317.
- The Compose stack includes Prometheus, Grafana, and Tempo. `make dev` starts them on ports 9090, 3001, and 3200 respectively, and Prometheus scrapes the host-running API through `host.docker.internal`.
- Grafana uses `grafana/provisioning` and imports the application dashboard from `grafana/dashboards`. Run `make dev` from the repository root to start the configured local stack.
- Set `GRAFANA_ADMIN_USER` and `GRAFANA_ADMIN_PASSWORD` in `infra/.env` before the first Grafana startup. These configure Grafana's initial admin account; the observability button does not transmit credentials to the browser. Log in once at `http://localhost:3001`, then Grafana keeps the session in its browser cookie.

To enable backend instrumentation and the frontend status page, set:

```dotenv
OBSERVABILITY_ENABLED=true
PROMETHEUS_METRICS_ENABLED=true
OTEL_SERVICE_NAME=fullstack-blueprint
OTEL_TRACES_EXPORTER=otlp
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
GRAFANA_PUBLIC_URL=http://localhost:3001
PROMETHEUS_PUBLIC_URL=http://localhost:9090
TEMPO_PUBLIC_URL=http://localhost:3200
```

Restart the backend, make requests to `/health/live`, and check Prometheus targets and Grafana Explore. Set `SENTRY_DSN` separately if you use Sentry. Keep scrape and tracing endpoints within the trusted observability network.
