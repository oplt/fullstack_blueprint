.DEFAULT_GOAL := help
SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

# Self-contained inline validation code; no direct repository Python/shell helper invocation.
define ARCHITECTURE_CODE
import ast, re
from pathlib import Path
root = Path.cwd(); backend = root / "backend"; modules = backend / "modules"
allowed = {
"ai/jobs.py": "backend.modules.events.domain.DomainEvent backend.modules.events.models.OutboxEvent backend.modules.events.public.record_event backend.modules.events.public.latest_delivery_states",
"messaging/installations.py": "backend.modules.projects.permissions.SqlAlchemyProjectAccessPort",
"messaging/policies.py": "backend.modules.projects.permissions.SqlAlchemyProjectAccessPort",
"projects/repository.py": "backend.modules.identity.models.User backend.modules.identity.public.UserSummary backend.modules.identity.public.user_summary",
"projects/service.py": "backend.modules.calendar.cache.invalidate_calendar_cache backend.modules.identity.public.UserSummary backend.modules.identity.public.get_active_user backend.modules.notifications.public.record_in_app_notification",
"projects/router.py": "backend.modules.identity.dependencies.get_current_user backend.modules.identity.models.User backend.modules.identity.public.UserSummary backend.modules.identity.public.user_summary",
"projects/tools.py": "backend.modules.agents.contracts.ApprovalRequirement backend.modules.agents.contracts.ToolAuditPolicy backend.modules.agents.contracts.ToolDefinition backend.modules.agents.contracts.ToolExecutionContext backend.modules.agents.contracts.ToolExecutionDenied backend.modules.agents.contracts.ToolSideEffect backend.modules.agents.contracts.TypedToolRegistry"}
errors, observed = [], set()
files = sorted(p for p in modules.rglob("*.py") if not {"tests", "eval"}.intersection(p.relative_to(modules).parts))
assert files, "No module files found"
routes = sorted([p for p in modules.rglob("*.py") if p.name in {"router.py", "routes.py", "_router.py", "_routes.py"} or p.name.endswith(("_router.py", "_routes.py"))] + [backend / "api/observability.py"])
for p in files:
    rel = p.relative_to(modules); parts = rel.parts; tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
    if p.name != "__init__.py" and not re.fullmatch(r"[a-z][a-z0-9_]*\.py", p.name): errors.append(f"{p}: filename is not snake_case")
    if p.name == "public.py":
        defs = {n.name for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))}
        valid = any(isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in n.targets) and isinstance(n.value, (ast.Tuple, ast.List)) and all(isinstance(i, ast.Constant) and isinstance(i.value, str) and i.value in defs for i in n.value.elts) for n in tree.body)
        if not valid: errors.append(f"{p}: invalid public exports")
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imports = [a.name for a in n.names]; targets = imports
        elif isinstance(n, ast.ImportFrom):
            imports = [n.module or ""]; package = ["backend", "modules", *parts[:-1]]
            mod = n.module or ""
            if n.level: mod = ".".join([*package[:len(package)-n.level+1], mod]).strip(".")
            targets = [f"{mod}.{a.name}" for a in n.names]
        else: continue
        for m in imports:
            first = m.split(".")[0]
            if (p.name == "domain.py" and first in {"fastapi","starlette","sqlalchemy","celery","redis","boto3","openai","anthropic"}) or (parts[0] == "projects" and p.name in {"service.py","permissions.py","errors.py"} and first in {"fastapi","starlette"}) or m.startswith(("backend.tests", "backend.modules.rag.eval")) or (p.name == "repository.py" and m.endswith(".router")) or ("infrastructure" in parts and ".application" in m): errors.append(f"{p}:{n.lineno}: forbidden import {m}")
        for m in targets:
            seg = m.split("."); foreign = (seg[:2] == ["backend","modules"] and len(seg) >= 3 and seg[2] != parts[0]) or seg[:2] == ["backend","workers"]
            if foreign and m not in allowed.get(rel.as_posix(), "").split(): observed.add(f"{rel.as_posix()} {m}")
legacy = (backend / "scripts/module-imports.legacy").read_text().splitlines(); recorded = set(legacy)
if legacy != sorted(recorded): errors.append("Legacy edges must be unique and sorted")
errors.extend(f"New module dependency: {e}" for e in sorted(observed-recorded)); errors.extend(f"Remove stale dependency: {e}" for e in sorted(recorded-observed))
for p in routes:
    tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and (".repository" in (n.module or "") or (n.module == "sqlalchemy" and any(a.name in {"select","insert","update","delete","text"} for a in n.names))): errors.append(f"{p}:{n.lineno}: forbidden route import")
        if isinstance(n, ast.Import) and any(".repository" in a.name for a in n.names): errors.append(f"{p}:{n.lineno}: forbidden repository import")
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)): continue
        sessions = {a.arg for a in (*n.args.args, *n.args.kwonlyargs, *n.args.posonlyargs) if (a.annotation and re.search(r"\bAsyncSession\b", ast.unparse(a.annotation))) or (not a.annotation and a.arg in {"db","session"})}
        for node in sorted(ast.walk(n), key=lambda x: getattr(x,"lineno",0)):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name) and node.value.id in sessions: sessions.update(t.id for t in node.targets if isinstance(t, ast.Name))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id in sessions and node.func.attr in {"add","add_all","refresh","scalars","commit","delete","execute","flush","rollback","scalar"}: errors.append(f"{p}:{node.lineno}: direct session operation")
if errors: print(chr(10).join(errors))
else: print(f"Architecture check passed ({len(routes)} routes, {len(recorded)} legacy edges)")
raise SystemExit(bool(errors))
endef
export ARCHITECTURE_CODE

define TEST_EVIDENCE_CODE
import sys, pytest
required = set(sys.argv[1].split())
seen, skipped = set(), []
class Evidence:
    def pytest_runtest_logreport(self, report):
        if report.skipped:
            skipped.append(report.nodeid)
        if report.when == "call" and report.passed:
            seen.update(required.intersection(report.keywords))
result = pytest.main(["-c", "backend/pyproject.toml", "backend/tests", "-m", sys.argv[2], "--junitxml=" + sys.argv[3]], plugins=[Evidence()])
missing = required - seen
if missing: print("Missing required markers:", sorted(missing))
if skipped: print("Skipped mandatory tests:", skipped)
raise SystemExit(int(result) or int(bool(missing or skipped)))
endef
export TEST_EVIDENCE_CODE

define COVERAGE_CODE
import sys, math
from defusedxml.ElementTree import parse
from pathlib import Path
p = Path(sys.argv[1])
assert 0 < p.stat().st_size <= 64 * 1024 * 1024
root = parse(p, forbid_dtd=True).getroot()
assert root.tag == "coverage"
for key, floor in [("line", .50), ("branch", .80 if sys.argv[2] == "1" else 0)]:
    rate = float(root.attrib[key + "-rate"])
    prefix = "lines" if key == "line" else "branches"
    covered, valid = (int(root.attrib[prefix + "-" + k]) for k in ("covered", "valid"))
    assert 0 <= covered <= valid and valid > 0 and math.isfinite(rate) and 0 <= rate <= 1
    assert abs(rate - covered / valid) <= .001
    print(f"{key} coverage: {rate:.2%} (floor {floor:.0%})")
    assert rate >= floor, f"{key} coverage below threshold"
endef
export COVERAGE_CODE

define RAG_CODE
import json, os, statistics, sys
from pathlib import Path
report = json.loads(Path(sys.argv[1]).read_text())
cases = report.get("cases") or []
positive = [c for c in cases if not c.get("no_answer_expected")]
assert positive and len(cases) == report.get("case_count"), "Missing benchmark cases"
for c in cases:
    assert c.get("citation_validation_status") not in {"NOT_RUN", "unstructured"}
    assert c.get("citation_structural_validity") == 1 and c.get("unsupported_claim_rate") == 0, c.get("id")
if report.get("embedding_provider") == "local":
    print("RAG structural gate passed; semantic quality not applicable to local embeddings")
else:
    for metric, env in [("recall_at_10", "RAG_RECALL_MIN"), ("mrr", "RAG_MRR_MIN"), ("ndcg_at_10", "RAG_NDCG_MIN")]:
        floor = float(os.environ[env])
        assert 0 <= floor <= 1 and statistics.mean(c[metric] for c in positive) >= floor, metric
    print("RAG structural and retrieval gates passed")
endef
export RAG_CODE

define OPENAPI_CODE
import json, sys
from pathlib import Path
from backend.api.main import app
from backend.api.openapi import build_openapi
from openapi_spec_validator import validate
contract = build_openapi(app)
validate(contract)
p = Path(sys.argv[1]); p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps(contract, indent=2, sort_keys=True, ensure_ascii=False) + chr(10), encoding="utf-8")
print("OpenAPI contract valid:", p)
endef
export OPENAPI_CODE

define BACKUP_CODE
import os, subprocess, tempfile
from pathlib import Path
from urllib.parse import urlsplit, unquote
u = urlsplit(os.environ["DATABASE_URL"])
assert u.scheme in {"postgresql", "postgres", "postgresql+asyncpg"} and u.hostname and u.username and u.path.strip("/") and not u.query and not u.fragment, "Use explicit PostgreSQL URL without query/fragment"
target = Path(os.environ["BACKUP_FILE"])
assert not target.exists() and not target.is_symlink(), "Backup already exists"
env = {k:v for k,v in os.environ.items() if not k.startswith("PG")}
env.update(PGPASSWORD=unquote(u.password or ""), PGCONNECT_TIMEOUT="5")
fd, tmp = tempfile.mkstemp(prefix=".backup-", dir=target.parent)
os.close(fd)
try:
    subprocess.run(["pg_dump", "--host", u.hostname, "--port", str(u.port or 5432), "--username", unquote(u.username), "--dbname", unquote(u.path[1:]), "--no-password", "--format=custom", "--file", tmp], env=env, check=True)
    subprocess.run(["pg_restore", "--list", "--", tmp], check=True, stdout=subprocess.DEVNULL)
    os.link(tmp, target)
    print("Backup saved:", target)
finally:
    os.unlink(tmp)
endef
export BACKUP_CODE

VENV ?= $(CURDIR)/backend/.venv/bin
VENV_BIN := $(abspath $(VENV))
BACKEND_PYTHON ?= $(VENV_BIN)/python
BACKEND_PORT ?= 8000
FRONTEND_PORT ?= 5173
MINIO_API_PORT ?= 9000
DEV_OPEN ?= 1
# Local development only: reclaim occupied API/Vite ports before startup.
DEV_KILL_PORTS ?= 1
DEV_MESSAGING_WORKER ?= 0
DEV_READY_TIMEOUT ?= 90
BACKEND_RELOAD ?= 1
# uv installs into the same environment used by Make.
export UV_PROJECT_ENVIRONMENT := $(abspath $(VENV_BIN)/..)
# Quality gates use Python assertions; never let inherited optimization disable them.
override export PYTHONOPTIMIZE := 0
COMPOSE_FILE ?= infra/docker-compose.yml
COMPOSE ?= docker compose --project-directory . -f "$(COMPOSE_FILE)" $(if $(wildcard infra/.env),--env-file infra/.env)
COMPOSE_PROFILES ?=
override IMAGE_SEVERITY := HIGH,CRITICAL
override LICENSE_SEVERITY := UNKNOWN,HIGH,CRITICAL
# Local test defaults; immutable digests are required by release.
POSTGRES_TEST_IMAGE ?= pgvector/pgvector:pg18
REDIS_TEST_IMAGE ?= redis:7-alpine
PREVIOUS_DB_REVISION ?=
PREVIOUS_OPENAPI ?=
PRODUCTION_BASE_URL ?=
PRODUCTION_API_URL ?=
PRODUCTION_E2E_CONFIRM ?= 0
override RAG_RECALL_MIN := 0.65
override RAG_MRR_MIN := 0.60
override RAG_NDCG_MIN := 0.55
RELEASE_IMAGE_REF ?=
RELEASE_CERT_IDENTITY ?=
RELEASE_CERT_ISSUER ?= https://token.actions.githubusercontent.com
export RELEASE_IMAGE_REF RELEASE_CERT_IDENTITY RELEASE_CERT_ISSUER
# Extra tools are installed/pinned by CI, never silently downloaded here.
SAST_CONFIG ?= p/default

E2E_BACKEND_PORT ?= 18000
E2E_FRONTEND_PORT ?= 15173
PWA_PORT ?= 14173
ARTIFACTS ?= .audit-artifacts
ARTIFACT_DIR := $(abspath $(ARTIFACTS))
export BACKEND_PYTHON BACKEND_PORT FRONTEND_PORT DEV_OPEN BACKEND_RELOAD DEV_MESSAGING_WORKER DEV_READY_TIMEOUT DEV_KILL_PORTS
export PREVIOUS_DB_REVISION PREVIOUS_OPENAPI PRODUCTION_BASE_URL PRODUCTION_API_URL PRODUCTION_E2E_CONFIRM RAG_RECALL_MIN RAG_MRR_MIN RAG_NDCG_MIN

# Public selectors are only for genuinely different operational actions.
ACTION ?= check
UPGRADE ?= 0
# Indirect recursive call prevents mixed operational recipes executing during make -n.
MAKE_CMD = $(MAKE) -f "$(abspath $(firstword $(MAKEFILE_LIST)))"
export ACTION UPGRADE
# Internal release context; not a public quality profile.
_RELEASE ?= 0
.NOTPARALLEL:

# Use explicit tool checks instead of auto-installing on each invocation.
define require
	@missing=0; \
	for tool in $(1); do \
		if ! command -v "$$tool" >/dev/null 2>&1; then \
			echo "ERROR: Missing $$tool"; \
			missing=1; \
		fi; \
	done; \
	exit $$missing
endef

define ports_free
"$(BACKEND_PYTHON)" -c 'import socket,sys; raw=sys.argv[1:]; sys.exit("Use TCP ports in 1..65535, without leading zeros") if any(not p.isascii() or not p.isdecimal() or p.startswith("0") or len(p)>5 or not 1<=int(p)<=65535 for p in raw) else None; ports=list(map(int,raw)); sys.exit("Use distinct TCP ports") if len(set(ports))!=len(ports) else None; sockets=[]; exec("for p in ports:\n s=socket.socket()\n s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)\n try: s.bind((\"127.0.0.1\",p)); s.listen(1)\n except OSError as e: sys.exit(f\"Port {p} unavailable: {e}. Stop its owner or change ports.\")\n sockets.append(s)")' $(foreach port,$(1) $(2),"$(port)")
endef

# Reused process/readiness functions (no generated shell files).
define process_helpers
stop_group() { local pid="$$1" end; [[ -n $$pid ]] || return 0; kill -TERM -- "-$$pid" 2>/dev/null || kill -TERM "$$pid" 2>/dev/null || true; end=$$((SECONDS+15)); while { kill -0 -- "-$$pid" 2>/dev/null || kill -0 "$$pid" 2>/dev/null; } && ((SECONDS<end)); do sleep .2; done; kill -KILL -- "-$$pid" 2>/dev/null || kill -KILL "$$pid" 2>/dev/null || true; wait "$$pid" 2>/dev/null || true; }; \
http_ok() { local code; code=$$(curl --noproxy '*' -fsS --max-time "$$1" -o /dev/null -w '%{http_code}' "$$2" 2>/dev/null) && [[ $$code == 2[0-9][0-9] ]]; }; \
wait_http() { local pid="$$1" timeout="$$2" url remaining end; shift 2; end=$$((SECONDS+timeout)); while ((SECONDS<end)); do if [[ -n $$pid ]] && ! kill -0 "$$pid" 2>/dev/null; then return 1; fi; local ok=1; for url in "$$@"; do remaining=$$((end-SECONDS)); if ((remaining<=0)) || ! http_ok "$$((remaining<2?remaining:2))" "$$url"; then ok=0; break; fi; done; ((ok)) && return 0; sleep .2; done; return 1; }
endef

# Use identical Alembic import path and validated, explicit environment in every suite.
define alembic_run
(cd backend && PYTHONPATH="$(CURDIR)$${PYTHONPATH:+:$$PYTHONPATH}" "$(BACKEND_PYTHON)" -m alembic $(1))
endef

# Start fresh, loopback-only PostgreSQL/Redis with random host ports and no named
# volumes. Each caller runs in a single shell and owns its cleanup trap.
define isolated_services
$(process_helpers); pg=; redis=; app_pid=; worker_pid=; api_container=; net=; cleanup() { \
  stop_group "$$app_pid"; stop_group "$$worker_pid"; \
  if [[ -n $$api_container ]]; then docker rm -fv "$$api_container" >/dev/null 2>&1 || true; fi; \
  if [[ -n $$redis ]]; then docker rm -fv "$$redis" >/dev/null 2>&1 || echo 'WARNING: Redis cleanup failed' >&2; fi; \
  if [[ -n $$pg ]]; then docker rm -fv "$$pg" >/dev/null 2>&1 || echo 'WARNING: PostgreSQL cleanup failed' >&2; fi; \
  if [[ -n $$net ]]; then docker network rm "$$net" >/dev/null 2>&1 || true; fi; \
}; trap cleanup EXIT; trap 'exit 130' INT; trap 'exit 143' TERM; \
docker_host=$${DOCKER_HOST:-}; if [[ -n $${DOCKER_CONTEXT:-} || -z $$docker_host ]]; then docker_host=$$(docker context inspect --format '{{.Endpoints.docker.Host}}'); fi; \
[[ $$docker_host == unix://* ]] || { echo 'ERROR: Disposable loopback tests require a local Unix-socket Docker daemon' >&2; exit 2; }; \
pg=$$(docker run --rm -d -e POSTGRES_USER=blueprint_test -e POSTGRES_PASSWORD=ephemeral_test_only -e POSTGRES_DB=blueprint_test -p 127.0.0.1::5432 "$(POSTGRES_TEST_IMAGE)"); \
redis=$$(docker run --rm -d -p 127.0.0.1::6379 "$(REDIS_TEST_IMAGE)"); \
pg_port=$$(docker port "$$pg" 5432/tcp | awk -F: 'NR==1 {print $$NF}'); redis_port=$$(docker port "$$redis" 6379/tcp | awk -F: 'NR==1 {print $$NF}'); \
[[ $$pg_port =~ ^[0-9]+$$ && $$redis_port =~ ^[0-9]+$$ ]]; \
end=$$((SECONDS+90)); ready=0; while ((SECONDS<end)); do if timeout 5 docker exec "$$pg" pg_isready -h 127.0.0.1 -U blueprint_test -d blueprint_test >/dev/null 2>&1 && timeout 5 docker exec "$$redis" redis-cli ping | grep -qx PONG; then ready=1; break; fi; sleep 1; done; \
if ((!ready)); then docker logs "$$pg" >&2 || true; docker logs "$$redis" >&2 || true; echo 'ERROR: Disposable services did not become ready' >&2; exit 1; fi; \
export APP_ENV=test DATABASE_URL="postgresql+asyncpg://blueprint_test:ephemeral_test_only@127.0.0.1:$$pg_port/blueprint_test" REDIS_URL="redis://127.0.0.1:$$redis_port/0"; \
export JWT_SECRET=$$("$(BACKEND_PYTHON)" -c 'import secrets; print(secrets.token_urlsafe(48))') JWT_ALGORITHM=HS256 ACCESS_TOKEN_EXPIRE_MINUTES=15 REFRESH_TOKEN_EXPIRE_DAYS=7 LOG_TO_FILE=false; \
export CELERY_TASK_ALWAYS_EAGER=true CELERY_BROKER_URL="$$REDIS_URL" CELERY_RESULT_BACKEND="$$REDIS_URL" STORAGE_BUCKET= SMTP_HOST= SENTRY_DSN= OTLP_ENDPOINT= OBSERVABILITY_ENABLED=false AI_ENABLED=false RAG_ENABLED=false MEMORY_ENABLED=false; \
unset RAG_INTEGRATION_DATABASE_URL E2E_TEST_EMAIL E2E_TEST_PASSWORD E2E_ADMIN_EMAIL E2E_ADMIN_PASSWORD E2E_AI_RAG; \
export HEALTH_READY_PUBLIC=true WORKER_HEALTH_REQUIRED=false COOKIE_SECURE=false REQUIRE_EMAIL_VERIFICATION=false COOKIE_DOMAIN= COOKIE_SAMESITE=lax ADMIN_SIGNUP_INVITE_CODE= ALLOWED_HOSTS=localhost,127.0.0.1 TRUSTED_PROXY_IPS= AI_MCP_ENABLED=false INTEGRATIONS_ENABLED=false ANALYTICS_ENABLED=false ANALYTICS_POSTHOG_ENABLED=false AI_DEFAULT_PROVIDER=local AI_EMBEDDING_PROVIDER=local; \
export OPENAI_API_KEY=''; \
export ANTHROPIC_API_KEY=''
endef

# Pytest discovery, marker registration and strictness live in pyproject.toml.
PYTEST = "$(BACKEND_PYTHON)" -m pytest -c backend/pyproject.toml

# Run each runtime cohort once. Require a passing test for every risk marker,
# and reject skips in mandatory cohorts. Priority: production > worker > AI > integration.
CORE_MARKERS := integration security migration tenant_isolation auth_security csrf_cors rate_limits connection_leaks
AI_MARKERS := rag prompt_injection tool_authorization document_isolation memory_isolation malformed_ingestion provider_resilience embedding_compatibility ai_cost_controls answer_quality
WORKER_MARKERS := worker worker_retries
# Marker cohorts own these tests even when their files live in unit directories.
UNIT_EXCLUDE_MARKERS := production $(CORE_MARKERS) $(WORKER_MARKERS) $(AI_MARKERS)
join_or = $(subst $(space), or ,$(strip $(1)))
empty :=
space := $(empty) $(empty)
define mandatory_tests
"$(BACKEND_PYTHON)" -c "$$TEST_EVIDENCE_CODE" "$(1)" "$(2)" "$(ARTIFACT_DIR)/$(3)-junit.xml"
endef

# Run every independent stage even when an earlier stage fails. Stages are make
# targets; use target@dependency to record dependent stages as blocked instead
# of running them against a failed prerequisite.
define run_checks
	@mkdir -p "$(ARTIFACT_DIR)"; \
	 declare -A results=(); passed=0; failed=0; blocked=0; \
	 for spec in $(2); do \
	   stage=$${spec%%@*}; dep=; [[ $$spec != *@* ]] || dep=$${spec#*@}; \
	   printf '\n========== %s ==========%s\n' "$$stage" ""; \
	   if [[ -n $$dep && $${results[$$dep]:-missing} != PASS ]]; then \
	     results[$$stage]=BLOCKED; blocked=$$((blocked+1)); echo "BLOCKED: $$dep"; \
	   elif $(MAKE_CMD) --no-print-directory "$$stage"; then \
	     results[$$stage]=PASS; passed=$$((passed+1)); echo "PASS: $$stage"; \
	   else results[$$stage]=FAIL; failed=$$((failed+1)); echo "FAIL: $$stage"; fi; \
	 done; \
	 printf '\n========== %s SUMMARY ==========\n' "$(1)"; \
	 for spec in $(2); do stage=$${spec%%@*}; printf '%-8s %s\n' "$${results[$$stage]}" "$$stage"; done; \
	 printf 'Passed: %s | Failed: %s | Blocked: %s\n' "$$passed" "$$failed" "$$blocked"; \
	 ((failed == 0 && blocked == 0))
endef

# Primary commands; compatibility targets are defined below.
ifneq ($(strip $(foreach v,LEVEL SUITE MODE TARGET DEAD_CODE_MODE,$(if $(filter command,$(origin $(v))),$(v)))),)
$(error Removed quality selectors: use make check, make test or make build without LEVEL/SUITE/MODE/TARGET/DEAD_CODE_MODE)
endif
help: ## Show available commands.
	@awk 'BEGIN {FS=":.*## "} /^[a-zA-Z][a-zA-Z0-9-]*:.*## / {printf "  %-13s %s\n", $$1,$$2}' Makefile
	@printf '\nOperational selectors: infra/db ACTION=...; update UPGRADE=1. See command descriptions.\n'

doctor: _host-versions ## Validate all local, security and release tools and configuration.
	$(call require,uv node npm git curl docker)
	@uv --version; node --version; npm --version; docker compose version; docker info --format '{{.ServerVersion}}'
	@docker compose up --help | grep -- --wait-timeout >/dev/null || { echo 'Docker Compose must support --wait-timeout' >&2; exit 2; }
	@for f in backend/pyproject.toml backend/uv.lock frontend/package.json frontend/package-lock.json "$(COMPOSE_FILE)" Procfile.dev; do test -f "$$f" || { echo "ERROR: Missing $$f" >&2; exit 2; }; done
	@if [[ -x "$(BACKEND_PYTHON)" ]]; then $(MAKE_CMD) _versions _dev-config; else echo "INFO: Backend environment absent; run make setup"; fi
	$(call require,gitleaks trivy k6 setsid timeout pg_dump pg_restore psql shellcheck semgrep actionlint zizmor oasdiff lighthouse zap-baseline.py hadolint cosign)
	$(COMPOSE) --profile '*' config --quiet

setup: ## Initialize missing env files, install and validate.
	@for d in backend frontend infra; do if [[ -f "$$d/.env.example" && ! -e "$$d/.env" && ! -L "$$d/.env" ]]; then (umask 077; cp -n "$$d/.env.example" "$$d/.env"); echo "Created $$d/.env; review it before starting"; fi; done
	+$(MAKE) install
	+$(MAKE) _versions _dev-config

install: _host-versions ## Install locked dependencies and all browser engines.
	cd backend && uv sync --locked --all-extras $(if $(filter 1,$(_RELEASE)),--reinstall)
	cd frontend && npm ci
	cd frontend && ./node_modules/.bin/playwright install chromium firefox webkit

update: ## Refresh lockfiles and requirements; UPGRADE=1 upgrades allowed versions.
	$(call require,uv npm)
	@case "$$UPGRADE" in 0) cd backend && uv lock ;; 1) cd backend && uv lock --upgrade ;; *) echo 'UPGRADE=0|1' >&2; exit 2;; esac
	cd backend && uv export --quiet --locked --no-dev --no-emit-project -o requirements.txt
	@cd frontend; if [[ $$UPGRADE = 1 ]]; then npm update --package-lock-only --ignore-scripts; else npm install --package-lock-only --ignore-scripts; fi
	@echo 'Review lockfile changes, then run make install and make check.'

dev: ## Start one development supervisor per checkout.
	@mkdir -p .runtime
	+flock --nonblock --conflict-exit-code 73 .runtime/dev.lock $(MAKE) _dev-run

.PHONY: _dev-run
_dev-run:
	@$(BACKEND_PYTHON) -m backend.workers.dev_cleanup
	@$(BACKEND_PYTHON) scripts/check_dev_ports.py "$(BACKEND_PORT)" "$(FRONTEND_PORT)"
	+$(MAKE) _dev-services

.PHONY: _dev-services
_dev-services: _ports _db-check _dev-observability
	@$(MAKE) _dev-storage
	@case "$${DEV_WORKER_MODE:-isolated}" in \
	 isolated) workers='worker-general worker-maintenance worker-rag worker-ai-batch worker-speech worker-meeting-speech worker-meeting-analysis' ;; \
	 shared) workers='worker' ;; \
	 *) echo 'DEV_WORKER_MODE must be isolated|shared' >&2; exit 2;; esac; \
	 case "$${DEV_SPEECH_SPLIT:-0}" in \
	 0) : ;; \
	 1) if [[ "$${DEV_WORKER_MODE:-isolated}" = isolated ]]; then workers="$${workers/worker-speech/worker-speech-interactive worker-speech-batch}"; fi ;; \
	 *) echo 'DEV_SPEECH_SPLIT must be 0|1' >&2; exit 2;; esac; \
	 case "$$DEV_MESSAGING_WORKER" in \
	 0) exec "$(VENV_BIN)/honcho" -e /dev/null -f Procfile.dev start backend frontend $$workers beat ;; \
	 1) exec "$(VENV_BIN)/honcho" -e /dev/null -f Procfile.dev start backend frontend $$workers beat messaging-worker ;; \
	 *) echo 'DEV_MESSAGING_WORKER must be 0|1' >&2; exit 2;; esac

.PHONY: _dev-observability
_dev-observability:
	$(COMPOSE) up -d --wait --wait-timeout 90 prometheus tempo grafana

_dev-storage:
	@if "$(BACKEND_PYTHON)" -c 'import sys; from urllib.parse import urlsplit; from backend.core.config import settings; endpoint=urlsplit(settings.STORAGE_ENDPOINT_URL); sys.exit(0 if settings.STORAGE_PROVIDER == "s3" and settings.STORAGE_REQUIRED and settings.STORAGE_BUCKET and endpoint.hostname in {"127.0.0.1", "localhost", "::1"} and endpoint.port == int(sys.argv[1]) else 1)' "$(MINIO_API_PORT)"; then \
	  $(MAKE) dev-storage-up dev-storage-check; \
	fi

dev-storage-up: ## Start the optional private MinIO development service and verify liveness.
	@test -s infra/.env || { echo 'Set MINIO_ROOT_USER and MINIO_ROOT_PASSWORD in infra/.env first' >&2; exit 2; }
	$(COMPOSE) --profile storage up -d minio
	@for attempt in {1..20}; do \
	  if curl --noproxy '*' --fail --silent --max-time 2 http://127.0.0.1:$(MINIO_API_PORT)/minio/health/live >/dev/null; then exit 0; fi; \
	  sleep .5; \
	done; \
	echo 'MinIO did not become ready on port $(MINIO_API_PORT)' >&2; exit 1

dev-storage-check: ## Check MinIO liveness and the configured backend storage bucket.
	@curl --noproxy '*' --fail --silent --show-error --max-time 5 http://127.0.0.1:$(MINIO_API_PORT)/minio/health/live >/dev/null
	@"$(BACKEND_PYTHON)" -c 'import asyncio; from backend.core.storage import object_storage; status=asyncio.run(object_storage.check_connection_status()); print(f"Object storage: {status}"); raise SystemExit(0 if status == "ready" else 1)'

messaging-worker: ## Run the optional messaging delivery worker (MESSAGING_ENABLED=true).
	@exec "$(BACKEND_PYTHON)" -m backend.modules.messaging.worker

infra: ## ACTION=up|down|check|status|logs; down preserves volumes.
	@case "$$ACTION" in \
	 up) $(COMPOSE) $(COMPOSE_PROFILES) up -d --wait --wait-timeout 90 ;; \
	 down) $(COMPOSE) $(COMPOSE_PROFILES) down ;; \
	 check) $(COMPOSE) --profile '*' config --quiet ;; \
	 logs) $(COMPOSE) $(COMPOSE_PROFILES) logs --follow --tail=100 ;; \
	 status) $(process_helpers); status=0; for endpoint in "http://127.0.0.1:$(BACKEND_PORT)/health/live" "http://127.0.0.1:$(BACKEND_PORT)/health/ready" "http://127.0.0.1:$(FRONTEND_PORT)/"; do if http_ok 3 "$$endpoint"; then echo "UP $$endpoint"; else echo "DOWN $$endpoint"; status=1; fi; done; $(MAKE_CMD) _db-check || status=1; $(COMPOSE) ps || status=1; exit $$status ;; \
	 *) echo 'ACTION=up|down|check|status|logs' >&2; exit 2 ;; esac

db: ## ACTION=check|migrate|backup|restore; destructive actions require confirmation.
	+@case "$$ACTION" in check|migrate|backup|restore) $(MAKE) "_db-$$ACTION" ;; *) echo 'ACTION=check|migrate|backup|restore' >&2; exit 2;; esac

fix: ## Apply safe backend and frontend corrections.
	"$(VENV_BIN)/ruff" check backend --fix-only
	"$(VENV_BIN)/ruff" format backend
	@status=0; "$(VENV_BIN)/ruff" check backend || status=1; (cd frontend && npm run format) || status=1; (cd frontend && npm run lint -- --fix) || status=1; exit $$status

test: _fresh-artifacts ## Run complete local backend and frontend tests.
	$(call run_checks,test,_backend-test _frontend-test)

check: _fresh-artifacts ## Run all static, security, infrastructure and local test checks.
	$(call run_checks,check,$(STATIC_STAGES) _installed-dependencies $(SECURITY_STAGES) _frontend-audit $(INFRA_STAGES) _backend-unit _backend-migration _backend-integration _backend-worker _backend-rag _backend-production _frontend-unit _frontend-compile _frontend-pwa-check@_frontend-compile _frontend-perf-check@_frontend-compile _frontend-e2e@_frontend-compile)

check-fast: _fresh-artifacts ## Run static, architecture and contract checks without tests or security scans.
	$(call run_checks,check-fast,$(FAST_STAGES))

build: _fresh-artifacts ## Build and validate frontend, Storybook and containers; generate SBOMs.
	$(call run_checks,build,$(FRONTEND_STAGES) _frontend-build _container-build)

clean: ## Remove known generated artifacts; preserve env files and database volumes.
	@rm -rf -- backend/.pytest_cache backend/.ruff_cache backend/.mypy_cache .pytest_cache .ruff_cache .mypy_cache frontend/dist frontend/coverage frontend/playwright-report frontend/test-results frontend/storybook-static frontend/node_modules/.vite .audit-artifacts
	@# Only clean custom artifact directories inside the repository, and only known artifacts.
	@if [[ "$(ARTIFACT_DIR)" != "$(CURDIR)/.audit-artifacts" && "$(ARTIFACT_DIR)" != "$(CURDIR)" && "$(ARTIFACT_DIR)" != / && -d "$(ARTIFACT_DIR)" && ! -L "$(ARTIFACT_DIR)" && $$(realpath -e -- "$(ARTIFACT_DIR)") == "$$(realpath -e -- "$(CURDIR)")/"* ]]; then find "$(ARTIFACT_DIR)" -maxdepth 1 -type f \( -name backend-junit.xml -o -name backend-coverage.xml -o -name backend-db-junit.xml -o -name integration-junit.xml -o -name unmarked-junit.xml -o -name worker-junit.xml -o -name security-junit.xml -o -name rag-junit.xml -o -name worker.log -o -name dependency-advisories.json -o -name current-openapi.json -o -name zap-report.html -o -name zap-report.json -o -name lighthouse.json -o -name e2e-services.log -o -name pwa-preview.log -o -name rag-evaluation.json -o -name production-image.log -o -name "*.sbom.json" -o -name migration-junit.xml -o -name production-junit.xml -o -name visual-regression-junit.xml -o -name security-headers-junit.xml -o -name accessibility-junit.xml -o -name design-tokens-junit.xml -o -name deptry.json -o -name jscpd-frontend.json -o -name jscpd-backend.json \) -delete; fi

release: ## Install, check, test, build and verify the production candidate.
	+$(MAKE) _release-ready
	+$(MAKE) install _RELEASE=1
	+$(MAKE) check _RELEASE=1
	+$(MAKE) -k _frontend-build _container-build _production-check _RELEASE=1

# Operational helpers
_migration-check:
	@heads=$$( $(call alembic_run,heads) ); printf '%s\n' "$$heads"; \
	 [[ $$(grep -c '(head)' <<< "$$heads" || true) = 1 ]] || { echo 'ERROR: Expected one Alembic head' >&2; exit 1; }

_host-versions:
	$(call require,uv node npm)
	@node -e 'const [a,b]=process.versions.node.split(".").map(Number); if(a<22 || (a===22 && b<19)) process.exit(1)' || { echo 'ERROR: Node >=22.19 required' >&2; exit 2; }

_versions: _host-versions
	@test -x "$(BACKEND_PYTHON)" || { echo 'Run make install first' >&2; exit 2; }
	@"$(BACKEND_PYTHON)" -c 'import sys,tomllib,subprocess; from packaging.specifiers import SpecifierSet; p=tomllib.load(open("backend/pyproject.toml","rb")); req=p["project"]["requires-python"]; uv_req=p.get("tool",{}).get("uv",{}).get("required-version"); uv_ver=subprocess.check_output(["uv","--version"],text=True).split()[1]; sys.exit("Python version must satisfy "+req) if not SpecifierSet(req).contains(".".join(map(str,sys.version_info[:3])),prereleases=True) else None; sys.exit("uv version must satisfy "+uv_req) if uv_req and not SpecifierSet(uv_req).contains(uv_ver,prereleases=True) else None; print("Python and uv version requirements satisfied")'

_dev-config:
	@"$(BACKEND_PYTHON)" -c 'from backend.core.config import settings; import sys; sys.exit("Refusing local operation outside development") if settings.APP_ENV.lower() not in {"dev","development","local"} else None; print("Backend development settings valid")'

_local-ready:
	$(call require,uv node npm curl)
	@test -x "$(BACKEND_PYTHON)" && test -x "$(VENV_BIN)/honcho" || { echo 'ERROR: Run make install first' >&2; exit 2; }
	@test -x frontend/node_modules/.bin/vite || { echo 'ERROR: Run make install first' >&2; exit 2; }

_ports: _versions _local-ready _dev-config
	@[[ $$DEV_OPEN = 0 || $$DEV_OPEN = 1 ]] && [[ $$DEV_MESSAGING_WORKER = 0 || $$DEV_MESSAGING_WORKER = 1 ]] && [[ $$BACKEND_RELOAD = 0 || $$BACKEND_RELOAD = 1 ]] || { echo "DEV_OPEN, DEV_MESSAGING_WORKER and BACKEND_RELOAD must be 0 or 1" >&2; exit 2; }
	@[[ $$DEV_READY_TIMEOUT =~ ^[1-9][0-9]{0,2}$$ ]] && ((DEV_READY_TIMEOUT<=600)) || { echo "DEV_READY_TIMEOUT must be 1..600 seconds" >&2; exit 2; }
	@[[ $$DEV_KILL_PORTS = 0 || $$DEV_KILL_PORTS = 1 ]] || { echo 'DEV_KILL_PORTS must be 0 or 1' >&2; exit 2; }
	@# Validate both configured development ports before sending any signals.
	@for port in "$$BACKEND_PORT" "$$FRONTEND_PORT"; do \
	  [[ $$port =~ ^[1-9][0-9]{0,4}$$ ]] && ((10#$$port<=65535)) || { echo 'Use TCP ports in 1..65535, without leading zeros' >&2; exit 2; }; \
	done; [[ $$BACKEND_PORT != "$$FRONTEND_PORT" ]] || { echo 'Use distinct TCP ports' >&2; exit 2; }
	@if [[ $$DEV_KILL_PORTS = 1 ]]; then \
	  echo "Releasing development ports $$BACKEND_PORT and $$FRONTEND_PORT..."; \
	  port_free() { "$(BACKEND_PYTHON)" -S -c 'import socket,sys; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1); s.bind(("127.0.0.1",int(sys.argv[1]))); s.listen(1)' "$$1" >/dev/null 2>&1; }; \
	  signal_listeners() { local port="$$1" signal="$$2" listeners pid cmd; \
	    listeners=$$(ss -H -ltnp "sport = :$$port") || return 1; \
	    while [[ $$listeners =~ pid=([0-9]+), ]]; do \
	      pid=$${BASH_REMATCH[1]}; listeners=$${listeners#*pid=$$pid,}; \
	      [[ $$pid != "$$$$" && $$pid != "$$PPID" ]] || continue; \
	      kill -0 "$$pid" 2>/dev/null || continue; \
	      cmd=$$(tr '\0' ' ' <"/proc/$$pid/cmdline" 2>/dev/null || true); \
	      if [[ "$$cmd" != *"uvicorn"* && "$$cmd" != *"backend.api.main"* && "$$cmd" != *"vite"* && "$$cmd" != *"npm run dev"* ]]; then \
	        echo "Refusing to signal PID $$pid (TCP port $$port): unrelated process"; \
	        continue; \
	      fi; \
	      echo "Sending SIG$$signal to PID $$pid (TCP port $$port)"; \
	      kill -s "$$signal" "$$pid" 2>/dev/null || true; \
	    done; \
	  }; \
	  for port in "$$BACKEND_PORT" "$$FRONTEND_PORT"; do \
	    port_free "$$port" && continue; \
	    command -v ss >/dev/null 2>&1 || { echo 'ERROR: Install iproute2 (ss) or stop the port owner manually' >&2; exit 1; }; \
	    signal_listeners "$$port" TERM; \
	    end=$$((SECONDS+5)); while ((SECONDS<end)); do port_free "$$port" && break; sleep .2; done; \
	    if ! port_free "$$port"; then \
	      signal_listeners "$$port" KILL; \
	      end=$$((SECONDS+2)); while ((SECONDS<end)); do port_free "$$port" && break; sleep .2; done; \
	    fi; \
	  done; \
	fi
	@$(call ports_free,$(BACKEND_PORT),$(FRONTEND_PORT))

_db-check: _dev-config
	@"$(BACKEND_PYTHON)" -c 'import os,sys,subprocess; from backend.core.config import settings; env=dict(os.environ,DATABASE_URL=str(settings.DATABASE_URL),APP_ENV=settings.APP_ENV,PYTHONPATH=os.getcwd()+os.pathsep+os.environ.get("PYTHONPATH","")); cmd=[sys.executable,"-m","alembic"]; heads=subprocess.check_output(cmd+["heads"],cwd="backend",env=env,text=True,timeout=15).splitlines(); current=subprocess.check_output(cmd+["current"],cwd="backend",env=env,text=True,timeout=20).splitlines(); expected=[x.strip() for x in heads if x.strip().endswith("(head)")]; actual={x.strip() for x in current if x.strip()}; sys.exit("Database not at its single Alembic head. Review and run make db ACTION=migrate MIGRATE_CONFIRM=1") if len(expected)!=1 or actual!=set(expected) else None; print("PostgreSQL: connected; Alembic revision current")'
	@"$(BACKEND_PYTHON)" -c 'from backend.core.config import settings; from redis import Redis; import sys; client=Redis.from_url(str(settings.REDIS_URL),socket_connect_timeout=5,socket_timeout=5); sys.exit("Redis PING failed") if not client.ping() else None; client.close(); print("Redis: connected")'

_db-migrate: _dev-config
	@test "$${MIGRATE_CONFIRM:-0}" = 1 || { echo 'Review backend/.env and DATABASE_URL, then use make db ACTION=migrate MIGRATE_CONFIRM=1' >&2; exit 2; }
	@"$(BACKEND_PYTHON)" -c 'import os,sys,subprocess; from backend.core.config import settings; from urllib.parse import urlsplit; u=urlsplit(str(settings.DATABASE_URL)); sys.exit("Refusing migration outside local development") if settings.APP_ENV.lower() not in {"dev","development","local"} or u.scheme not in {"postgresql","postgresql+asyncpg","postgres"} or u.hostname not in {"localhost","127.0.0.1","::1"} or u.query or u.fragment or not u.path.strip("/") else None; print(f"Migration target: {u.hostname}:{u.port or 5432}{u.path}",flush=True); env=dict(os.environ,DATABASE_URL=str(settings.DATABASE_URL),APP_ENV=settings.APP_ENV,PYTHONPATH=os.getcwd()+os.pathsep+os.environ.get("PYTHONPATH","")); subprocess.run([sys.executable,"-m","alembic","upgrade","head"],cwd="backend",env=env,check=True)'

_db-backup:
	$(call require,pg_dump pg_restore)
	@test -n "$${DATABASE_URL:-}" && test -n "$${BACKUP_FILE:-}" || { echo 'Set DATABASE_URL and BACKUP_FILE in your shell' >&2; exit 2; }
	@test ! -e "$$BACKUP_FILE" && test ! -L "$$BACKUP_FILE" || { echo 'Refusing to overwrite an existing backup' >&2; exit 2; }
	@umask 077; "$(BACKEND_PYTHON)" -c "$$BACKUP_CODE"

_db-restore:
	$(call require,pg_restore psql)
	@test "$${CONFIRM_RESTORE:-}" = YES && test -f "$${BACKUP_FILE:-}" && test -n "$${TARGET_DATABASE_URL:-}" || { echo 'Set CONFIRM_RESTORE=YES, BACKUP_FILE and TARGET_DATABASE_URL' >&2; exit 2; }
	@"$(BACKEND_PYTHON)" -c 'import os,re,subprocess,sys; from urllib.parse import urlsplit,unquote; u=urlsplit(os.environ["TARGET_DATABASE_URL"]); host=u.hostname; db=unquote(u.path[1:]); user=unquote(u.username or ""); password=unquote(u.password or ""); valid=u.scheme in {"postgresql","postgres","postgresql+asyncpg"} and host in {"127.0.0.1","::1"} and not u.query and not u.fragment and re.fullmatch(r"[A-Za-z0-9_]+_(test|restore)",db) and re.fullmatch(r"[A-Za-z0-9_]+",user) and bool(password); sys.exit("Refusing unsafe restore URL: use literal loopback, explicit credentials and a *_test or *_restore database, no query/fragment") if not valid else None; env={k:v for k,v in os.environ.items() if not k.startswith("PG")}; env.update(PGPASSWORD=password,PGCONNECT_TIMEOUT="5"); args=["--host",host,"--port",str(u.port or 5432),"--username",user,"--dbname",db,"--no-password"]; identity=subprocess.check_output(["psql",*args,"-XAt","-v","ON_ERROR_STOP=1","-c","SELECT current_database() || chr(124) || host(inet_server_addr())"],env=env,text=True,timeout=15).strip(); allowed={db+"|127.0.0.1",db+"|::1"}; container=os.environ.get("RESTORE_CONTAINER", ""); exec("if container:\n import json\n docker_host=os.environ.get(\"DOCKER_HOST\") or subprocess.check_output([\"docker\",\"context\",\"inspect\",\"--format\",\"{{.Endpoints.docker.Host}}\"],text=True,timeout=10).strip()\n if not docker_host.startswith(\"unix://\"): sys.exit(\"Restore requires a local Docker daemon\")\n info=json.loads(subprocess.check_output([\"docker\",\"inspect\",\"--type\",\"container\",container],text=True,timeout=10))[0]\n mappings=info[\"NetworkSettings\"][\"Ports\"].get(\"5432/tcp\") or []\n if not any(x[\"HostIp\"]==host and x[\"HostPort\"]==str(u.port or 5432) for x in mappings): sys.exit(\"Docker restore port mapping mismatch\")\n allowed={db+\"|\"+a for n in info[\"NetworkSettings\"][\"Networks\"].values() for a in (n.get(\"IPAddress\"),n.get(\"GlobalIPv6Address\")) if a}"); sys.exit("Database identity mismatch") if identity not in allowed else None; dump=os.environ["BACKUP_FILE"]; subprocess.run(["pg_restore","--list", "--",dump],env=env,check=True,stdout=subprocess.DEVNULL); subprocess.run(["pg_restore",*args,"--clean","--if-exists","--no-owner","--no-privileges","--exit-on-error","--single-transaction","--",dump],env=env,check=True)'


STATIC_STAGES := _migration-check _backend-lock _backend-requirements _backend-ruff _backend-format _backend-type pylint-check _import-lint _architecture-policy _backend-vulture dead-deps-backend _frontend-lint _frontend-architecture _frontend-type _frontend-format _frontend-api _openapi-contract _frontend-knip _duplicate-frontend _duplicate-backend
FAST_STAGES := _backend-ruff _backend-format _backend-type _import-lint _architecture-policy _frontend-lint _frontend-architecture _frontend-type _frontend-format _frontend-api _openapi-contract
FRONTEND_STAGES := _frontend-lint _frontend-architecture _frontend-type _frontend-format _frontend-api _openapi-contract _frontend-knip
SECURITY_STAGES := _pip-audit _dependency-advisories _gitleaks-dir _gitleaks-staged _gitleaks-history _font-license _python-licenses _license-scan _config-scan _sast
INFRA_STAGES := _compose-config _procfile-shellcheck _tracked-shellcheck _actionlint _zizmor _dockerfile-lint

_backend-check:
	$(call run_checks,backend-check,_migration-check _backend-lock _backend-requirements _backend-ruff _backend-format _backend-type pylint-check _import-lint _architecture-policy _backend-vulture dead-deps-backend)

_backend-lock:
	cd backend && uv lock --check

_backend-requirements:
	@tmp=$$(mktemp); trap 'rm -f "$$tmp"' EXIT; cd backend; \
	 uv export --quiet --locked --no-dev --no-emit-project --no-header -o "$$tmp"; \
	 diff -u <(sed '/^# This file was autogenerated by uv/d; /^#    uv export /d' requirements.txt) "$$tmp"

_backend-ruff:
	"$(VENV_BIN)/ruff" check backend

_backend-format:
	"$(VENV_BIN)/ruff" format --check backend

_backend-type:
	cd backend && "$(VENV_BIN)/pyright" -p pyproject.toml

_backend-vulture:
	cd backend && "$(VENV_BIN)/vulture" --min-confidence 100

# Remove known previous-run evidence so a skipped stage cannot look fresh.
_fresh-artifacts:
	@mkdir -p "$(ARTIFACT_DIR)"
	@find "$(ARTIFACT_DIR)" -maxdepth 1 -type f \( \
		-name '*-summary.json' -o -name '*-junit.xml' -o -name 'backend-coverage.xml' \
		-o -name 'current-openapi.json' -o -name 'dependency-advisories.json' \
		-o -name 'rag-evaluation.json' -o -name 'worker.log' -o -name 'e2e-services.log' \
		-o -name 'pwa-preview.log' -o -name 'production-image.log' -o -name 'jscpd-*.json' \
		-o -name 'deptry.json' -o -name '.frontend-build.stamp' \) -delete

_frontend-check:
	$(call run_checks,frontend-check,$(FRONTEND_STAGES))

_frontend-lint:
	cd frontend && npm run lint

_frontend-architecture:
	cd frontend && npm run architecture:test && npm run architecture:check

_frontend-type:
	cd frontend && npm run typecheck

_frontend-format:
	cd frontend && npm run format:check

_frontend-api:
	@tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
	 SETTINGS_API_ENABLED=true ADMIN_API_ENABLED=true "$(BACKEND_PYTHON)" -c "$$OPENAPI_CODE" "$$tmp/openapi.json"; \
	 node frontend/scripts/generate-api-types.mjs "$$tmp/openapi.json" "$$tmp/types.ts"; \
	 diff -u frontend/src/lib/generated/openapi.json "$$tmp/openapi.json"; \
	 diff -u frontend/src/lib/generated/types.ts "$$tmp/types.ts"

_openapi-contract:
	@"$(BACKEND_PYTHON)" -c "$$OPENAPI_CODE" "$(ARTIFACT_DIR)/current-openapi.json"
	@if [[ "$(_RELEASE)" = 1 ]]; then command -v oasdiff >/dev/null; oasdiff breaking "$$PREVIOUS_OPENAPI" "$(ARTIFACT_DIR)/current-openapi.json" --fail-on ERR; fi

_frontend-knip:
	cd frontend && npm run knip

_infra-check:
	$(call run_checks,infra-check,$(INFRA_STAGES))

_compose-config:
	$(COMPOSE) --profile '*' config --quiet

_procfile-shellcheck:
	$(call require,shellcheck git)
	@while IFS= read -r line; do [[ -z $$line ]] || printf '%s\n' "$${line#*: }" | shellcheck --shell=sh -; done < Procfile.dev

_tracked-shellcheck:
	$(call require,shellcheck git)
	@git ls-files -z '*.sh' | xargs -0 -r shellcheck

_actionlint:
	$(call require,actionlint)
	actionlint

_zizmor:
	$(call require,zizmor)
	@# Offline zizmor evaluates workflow structure and pinning only; network-dependent checks are not run.
	zizmor --offline .github/workflows

_dockerfile-lint:
	$(call require,hadolint)
	@find infra -type f -iname '*Dockerfile*' -print0 | xargs -0 -r hadolint

_security-check:
	$(call run_checks,security-check,$(SECURITY_STAGES))

_pip-audit:
	@tmp=$$(mktemp); trap 'rm -f "$$tmp"' EXIT; cd backend; \
	 uv export --quiet --locked --all-extras --all-groups --no-emit-project --no-hashes -o "$$tmp"; \
	 "$(VENV_BIN)/pip-audit" --strict --no-deps --disable-pip --requirement "$$tmp"

_dependency-advisories:
	$(call require,trivy)
	@mkdir -p "$(ARTIFACT_DIR)"
	trivy fs --scanners vuln --include-dev-deps --exit-code 0 --format json --output "$(ARTIFACT_DIR)/dependency-advisories.json" --skip-dirs .git --skip-dirs backend/.venv --skip-dirs frontend/node_modules --skip-dirs "$(ARTIFACTS)" .
	@"$(BACKEND_PYTHON)" -c 'import json,sys,collections; r=json.load(open(sys.argv[1])); findings=[v for result in (r.get("Results") or []) for v in (result.get("Vulnerabilities") or [])]; counts=collections.Counter(v.get("Severity","UNKNOWN") for v in findings); print("Dependency vulnerability counts:",dict(counts)); [print(v.get("VulnerabilityID"),v.get("PkgName"),v.get("Severity")) for v in findings if v.get("Severity") in {"HIGH","CRITICAL"}]; sys.exit(1 if any(v.get("Severity") in {"HIGH","CRITICAL"} for v in findings) else 0)' "$(ARTIFACT_DIR)/dependency-advisories.json"

_gitleaks-dir:
	$(call require,gitleaks git)
	@tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
	 git ls-files -z --cached --others --exclude-standard | while IFS= read -r -d '' f; do if [[ "$(CURDIR)/$$f" == "$(ARTIFACT_DIR)/"* ]]; then continue; fi; if [[ -f $$f && ! -L $$f ]]; then mkdir -p "$$tmp/$$(dirname "$$f")"; cp -- "$$f" "$$tmp/$$f"; fi; done; \
	 args=(); if [[ -f .gitleaks.toml ]]; then args+=(--config "$(CURDIR)/.gitleaks.toml"); fi; if [[ -f .gitleaksignore ]]; then args+=(--gitleaks-ignore-path "$(CURDIR)/.gitleaksignore"); fi; \
	 gitleaks dir --redact "$${args[@]}" "$$tmp"

_gitleaks-staged:
	@args=(); if [[ -f .gitleaks.toml ]]; then args+=(--config "$(CURDIR)/.gitleaks.toml"); fi; if [[ -f .gitleaksignore ]]; then args+=(--gitleaks-ignore-path "$(CURDIR)/.gitleaksignore"); fi; gitleaks git --redact "$${args[@]}" --pre-commit --staged .

_gitleaks-history:
	gitleaks git --redact --log-opts=--all .

_font-license:
	@# Reviewed license allowlist (see infra/LICENSES.md for the review policy):
	@# OFL-1.1 is the bundled IBM Plex Mono font; MIT-0 and PSF-2.0 cover the locked
	@# cffi 2.1.1, greenlet 3.5.6 (MIT AND PSF-2.0) and typing-extensions 4.16.0 wheels.
	@cmp frontend/node_modules/@fontsource/ibm-plex-mono/LICENSE frontend/public/licenses/ibm-plex-mono.txt

_python-licenses:
	@cd backend && "$(BACKEND_PYTHON)" -c 'import importlib.metadata as m; expected={"cffi":"MIT-0","greenlet":"MIT AND PSF-2.0","typing-extensions":"PSF-2.0"}; bad={p:m.distribution(p).metadata.get("License-Expression") for p in expected if m.distribution(p).metadata.get("License-Expression")!=expected[p]}; assert not bad, f"Unexpected license metadata: {bad}"'

_license-scan:
	trivy fs --scanners license --severity "$(LICENSE_SEVERITY)" --ignored-licenses OFL-1.1,MIT-0,PSF-2.0,BlueOak-1.0.0 --exit-code 1 --skip-dirs .git --skip-dirs backend/.venv --skip-dirs frontend/node_modules --skip-dirs "$(ARTIFACTS)" .

_config-scan:
	trivy config --severity HIGH,CRITICAL --exit-code 1 infra

_sast:
	$(call require,semgrep)
	@# Scans tracked application sources; vendored environments and ignored artifacts follow .gitignore.
	semgrep scan --config "$(SAST_CONFIG)" --error --metrics=off backend frontend/src

_test-ready: _local-ready
	$(call require,docker curl timeout setsid)
	@docker info >/dev/null
	@test -x "$(VENV_BIN)/alembic" || { echo 'ERROR: Run make install first' >&2; exit 2; }
	@mkdir -p "$(ARTIFACT_DIR)"

_backend-unit: _local-ready
	@mkdir -p "$(ARTIFACT_DIR)"
	@rm -f "$(CURDIR)/.coverage" "$(ARTIFACT_DIR)/backend-coverage.xml" "$(ARTIFACT_DIR)/backend-junit.xml"
	@env -u RAG_INTEGRATION_DATABASE_URL APP_ENV=test DATABASE_URL=postgresql+asyncpg://blueprint@127.0.0.1:1/unused REDIS_URL=redis://127.0.0.1:1/0 CELERY_BROKER_URL=redis://127.0.0.1:1/0 CELERY_RESULT_BACKEND=redis://127.0.0.1:1/0 CELERY_TASK_ALWAYS_EAGER=true JWT_SECRET=$$("$(BACKEND_PYTHON)" -c 'import secrets; print(secrets.token_urlsafe(48))') JWT_ALGORITHM=HS256 ACCESS_TOKEN_EXPIRE_MINUTES=15 REFRESH_TOKEN_EXPIRE_DAYS=7 LOG_TO_FILE=false AI_ENABLED=false RAG_ENABLED=false MEMORY_ENABLED=false STORAGE_BUCKET= SMTP_HOST= OBSERVABILITY_ENABLED=false SENTRY_DSN= AI_MCP_ENABLED=false INTEGRATIONS_ENABLED=false ANALYTICS_ENABLED=false ANALYTICS_POSTHOG_ENABLED=false OPENAI_API_KEY='' AI_DEFAULT_PROVIDER=local AI_EMBEDDING_PROVIDER=local \
	 ANTHROPIC_API_KEY='' $(PYTEST) backend/tests/unit backend/tests/contracts backend/tests/architecture -m "not ($(call join_or,$(UNIT_EXCLUDE_MARKERS)))" --cov="$(CURDIR)/backend" --cov-config="$(CURDIR)/backend/pyproject.toml" --cov-branch --cov-report=term-missing --cov-report=xml:"$(ARTIFACT_DIR)/backend-coverage.xml" --junitxml="$(ARTIFACT_DIR)/backend-junit.xml"
	@"$(BACKEND_PYTHON)" -c "$$COVERAGE_CODE" "$(ARTIFACT_DIR)/backend-coverage.xml" "$(_RELEASE)"

_backend-migration: _test-ready
	@$(isolated_services); \
	 if [[ -n $$PREVIOUS_DB_REVISION ]]; then [[ $$PREVIOUS_DB_REVISION =~ ^[A-Za-z0-9_]+$$ ]]; $(call alembic_run,upgrade "$$PREVIOUS_DB_REVISION"); fi; \
	 $(call alembic_run,upgrade head); $(call alembic_run,check); \
	 docker exec "$$pg" psql -X -v ON_ERROR_STOP=1 -U blueprint_test -d blueprint_test -c "CREATE TABLE release_restore_probe (value text NOT NULL); INSERT INTO release_restore_probe VALUES ('restore-ok')"; \
	 docker exec "$$pg" pg_dump -U blueprint_test -Fc -f /tmp/blueprint.dump blueprint_test; \
	 docker exec "$$pg" createdb -U blueprint_test blueprint_restore; \
	 docker exec "$$pg" pg_restore -U blueprint_test -d blueprint_restore --exit-on-error --single-transaction --no-owner --no-privileges /tmp/blueprint.dump; \
	 [[ $$(docker exec "$$pg" psql -XAt -U blueprint_test -d blueprint_restore -c 'SELECT value FROM release_restore_probe') = restore-ok ]]; \
	 docker exec "$$pg" psql -X -v ON_ERROR_STOP=1 -U blueprint_test -d blueprint_restore -c 'DROP TABLE release_restore_probe'; \
	 export DATABASE_URL="$${DATABASE_URL%/*}/blueprint_restore"; $(call alembic_run,check); \
	 echo 'Migration, schema drift and disposable backup/restore passed'

_backend-integration: _test-ready
	@$(isolated_services); $(call alembic_run,upgrade head); $(call alembic_run,check); \
	 docker exec "$$pg" createdb -U blueprint_test blueprint_memory; \
	 docker exec "$$pg" psql -X -v ON_ERROR_STOP=1 -U blueprint_test -d blueprint_memory -c 'CREATE EXTENSION IF NOT EXISTS vector'; \
	 export MEMORY_INDEX_TEST_URL="$${DATABASE_URL%/*}/blueprint_memory" RAG_INTEGRATION_DATABASE_URL="$$DATABASE_URL"; \
	 $(call mandatory_tests,$(CORE_MARKERS),($(call join_or,$(CORE_MARKERS))) and not (production or $(call join_or,$(WORKER_MARKERS)) or $(call join_or,$(AI_MARKERS))),integration); \
	 $(PYTEST) backend/tests --ignore=backend/tests/unit --ignore=backend/tests/contracts --ignore=backend/tests/architecture --ignore=backend/tests/benchmarks -m "not ($(call join_or,$(UNIT_EXCLUDE_MARKERS)))" --junitxml="$(ARTIFACT_DIR)/unmarked-junit.xml"

_backend-worker: _test-ready
	@$(isolated_services); $(call alembic_run,upgrade head); $(call alembic_run,check); \
	 export CELERY_TASK_ALWAYS_EAGER=false WORKER_HEALTH_REQUIRED=true CELERY_CONCURRENCY=1; setsid "$(BACKEND_PYTHON)" -m backend.workers.run_worker >"$(ARTIFACT_DIR)/worker.log" 2>&1 & worker_pid=$$!; end=$$((SECONDS+45)); ready=0; while ((SECONDS<end)); do kill -0 "$$worker_pid" || break; if timeout 5 "$(BACKEND_PYTHON)" -c 'from backend.workers.celery_app import celery_app; import sys; sys.exit(not bool(celery_app.control.ping(timeout=2)))'; then ready=1; break; fi; sleep 1; done; ((ready)) || { tail -n 60 "$(ARTIFACT_DIR)/worker.log" >&2; exit 1; }; \
	 $(call mandatory_tests,$(WORKER_MARKERS),($(call join_or,$(WORKER_MARKERS))) and not production,worker)

_backend-rag: _test-ready
	@$(isolated_services); $(call alembic_run,upgrade head); $(call alembic_run,check); \
	 export AI_ENABLED=true RAG_ENABLED=true RAG_INTEGRATION_DATABASE_URL="$$DATABASE_URL" RAG_MALWARE_SCAN_ENABLED=false RAG_MALWARE_SCAN_REQUIRED=false RAG_MALWARE_SCANNER=none; \
	 $(call mandatory_tests,$(AI_MARKERS),($(call join_or,$(AI_MARKERS))) and not (production or $(call join_or,$(WORKER_MARKERS))),rag); \
	 "$(BACKEND_PYTHON)" -m backend.tests.evaluations.rag.run_end_to_end --report "$(ARTIFACT_DIR)/rag-evaluation.json" --generate; \
	 "$(BACKEND_PYTHON)" -c "$$RAG_CODE" "$(ARTIFACT_DIR)/rag-evaluation.json"

_backend-production: _test-ready
	@$(isolated_services); $(call alembic_run,upgrade head); $(call alembic_run,check); \
	 export APP_ENV=production COOKIE_SECURE=true RATE_LIMIT_FAIL_OPEN=false LOG_FORMAT=json FRONTEND_URL=https://localhost CORS_ALLOWED_ORIGINS=https://localhost ALLOWED_HOSTS=localhost,127.0.0.1 JWT_SECRET=$$("$(BACKEND_PYTHON)" -c 'import secrets; print(secrets.token_urlsafe(48))'); \
	 $(call mandatory_tests,production,production,production)

_backend-test:
	$(call run_checks,backend-test,_migration-check _backend-unit _backend-migration _backend-integration _backend-worker _backend-rag _backend-production)

# A stamp lets the E2E and artifact checks reuse the frontend build produced
# during this validation run. _fresh-artifacts clears it before a top-level run.
FRONTEND_BUILD_STAMP := $(ARTIFACT_DIR)/.frontend-build.stamp
$(FRONTEND_BUILD_STAMP):
	@mkdir -p "$(ARTIFACT_DIR)"
	cd frontend && npm run build
	@touch "$@"

_frontend-compile: $(FRONTEND_BUILD_STAMP)

_frontend-pwa-check: $(FRONTEND_BUILD_STAMP)
	cd frontend && npm run pwa:check

_frontend-perf-check: $(FRONTEND_BUILD_STAMP)
	cd frontend && npm run perf:check

_frontend-storybook-build:
	cd frontend && npm run storybook:build

_frontend-build:
	$(call run_checks,frontend-build,_frontend-compile _frontend-pwa-check@_frontend-compile _frontend-perf-check@_frontend-compile _frontend-storybook-build)

_frontend-unit: _local-ready
	@mkdir -p "$(ARTIFACT_DIR)"
	@test -f frontend/src/components/ui/a11y.axe.test.tsx && test -f frontend/src/components/ui/a11y.phase21.test.tsx
	cd frontend && CI=true npm run test:coverage -- --coverage.thresholds.lines=65 --coverage.thresholds.branches=55 --coverage.thresholds.functions=55 --coverage.thresholds.statements=65

_frontend-e2e: _test-ready $(FRONTEND_BUILD_STAMP)
	@$(call ports_free,$(E2E_BACKEND_PORT),$(E2E_FRONTEND_PORT))
	@$(isolated_services); \
	 export APP_ENV=dev BACKEND_PORT=$(E2E_BACKEND_PORT) FRONTEND_PORT=$(E2E_FRONTEND_PORT) DEV_OPEN=0 BACKEND_RELOAD=0 DEV_READY_TIMEOUT=90 E2E_RELAX_RATE_LIMITS=true; \
	 export FRONTEND_URL="http://127.0.0.1:$$FRONTEND_PORT" CORS_ALLOWED_ORIGINS="http://127.0.0.1:$$FRONTEND_PORT,http://localhost:$$FRONTEND_PORT" E2E_API_URL="http://127.0.0.1:$$BACKEND_PORT" E2E_BASE_URL="http://127.0.0.1:$$FRONTEND_PORT"; \
	 export E2E_WORKERS=1 ADMIN_API_ENABLED=false VITE_API_BASE=/api/v1 VITE_CSRF_COOKIE_NAME=blueprint_csrf VITE_CSRF_HEADER_NAME=X-CSRF-Token CSRF_COOKIE_NAME=blueprint_csrf CSRF_HEADER_NAME=X-CSRF-Token ACCESS_COOKIE_NAME=blueprint_access REFRESH_COOKIE_NAME=blueprint_refresh E2E_ACCESS_COOKIE=blueprint_access E2E_CSRF_COOKIE=blueprint_csrf; \
	 $(call alembic_run,upgrade head); $(call alembic_run,check); \
	 mkdir -p "$(ARTIFACT_DIR)"; setsid "$(VENV_BIN)/honcho" -e /dev/null -f Procfile.dev start backend frontend >"$(ARTIFACT_DIR)/e2e-services.log" 2>&1 & app_pid=$$!; \
	 wait_http "$$app_pid" 120 "$$E2E_API_URL/health/ready" "$$E2E_BASE_URL/" || { tail -n 80 "$(ARTIFACT_DIR)/e2e-services.log" >&2; exit 1; }; \
	 (cd frontend; for project in chromium firefox webkit; do env -u CI ./node_modules/.bin/playwright test --project="$$project" --workers=1 --forbid-only --retries=0 --reporter=line; done); \
	 if [[ "$(_RELEASE)" = 1 ]]; then \
	   test "$${AUDIT_LOAD_CONFIRM:-0}" = 1 || { echo 'Set AUDIT_LOAD_CONFIRM=1 for load testing the disposable release API' >&2; exit 2; }; \
	   command -v k6 >/dev/null; test -f k6/phase09.js; k6 run -e BASE_URL="$$E2E_API_URL" k6/phase09.js; \
	 fi
	$(call require,setsid curl npm)
	@$(process_helpers); [[ -f frontend/dist/index.html ]]; mkdir -p "$(ARTIFACT_DIR)"; $(call ports_free,$(PWA_PORT)); pid=; trap 'stop_group "$$pid"' EXIT; trap 'exit 130' INT; trap 'exit 143' TERM; \
	 (cd frontend && exec setsid npm run preview -- --host 127.0.0.1 --port "$(PWA_PORT)" --strictPort) >"$(ARTIFACT_DIR)/pwa-preview.log" 2>&1 & pid=$$!; \
	 url="http://127.0.0.1:$(PWA_PORT)"; wait_http "$$pid" 60 "$$url/" || { tail -n 80 "$(ARTIFACT_DIR)/pwa-preview.log" >&2; exit 1; }; \
	 cd frontend && PWA_BASE_URL="$$url" npm run pwa:browser

_frontend-test:
	$(call run_checks,frontend-test,_frontend-unit _frontend-compile _frontend-e2e@_frontend-compile)

_container-build:
	$(COMPOSE) --profile '*' config --quiet
	@if [[ "$(_RELEASE)" = 1 ]]; then command -v cosign >/dev/null; cosign verify --certificate-identity "$$RELEASE_CERT_IDENTITY" --certificate-oidc-issuer "$$RELEASE_CERT_ISSUER" "$$RELEASE_IMAGE_REF"; cosign verify-attestation --type slsaprovenance1 --certificate-identity "$$RELEASE_CERT_IDENTITY" --certificate-oidc-issuer "$$RELEASE_CERT_ISSUER" "$$RELEASE_IMAGE_REF"; docker pull "$$RELEASE_IMAGE_REF"; fi
	$(call require,docker trivy)
	@mkdir -p "$(ARTIFACT_DIR)"; \
	 config=$$($(COMPOSE) --profile '*' config --format json); \
	 if [[ "$(_RELEASE)" = 1 ]]; then \
	   [[ $$RELEASE_IMAGE_REF =~ @sha256:[0-9a-f]{64}$$ ]]; docker image inspect "$$RELEASE_IMAGE_REF" >/dev/null; \
	   images=$$(printf '%s' "$$config" | "$(BACKEND_PYTHON)" -c 'import json,sys; c=json.load(sys.stdin); excluded={"api","worker","migrate"}; assert all(c["services"][n].get("build",{}).get("dockerfile")=="infra/backend.Dockerfile" for n in excluded), "Release image reuse requires the same backend Dockerfile"; print("\n".join(sorted({s.get("image") or c["name"]+"-"+n for n,s in c["services"].items() if n not in excluded and (s.get("build") or s.get("image"))})))'); \
	   builders=$$(printf '%s' "$$config" | "$(BACKEND_PYTHON)" -c 'import json,sys; c=json.load(sys.stdin); print("\n".join(n for n,s in c["services"].items() if s.get("build") and n not in {"api","worker","migrate"}))'); \
	   $(COMPOSE) --profile '*' pull --ignore-buildable; if [[ -n $$builders ]]; then mapfile -t services <<< "$$builders"; $(COMPOSE) --profile '*' build "$${services[@]}"; fi; \
	   images=$$'\n'"$$images"$$'\n'"$$RELEASE_IMAGE_REF"; \
	 else \
	   images=$$(printf '%s' "$$config" | "$(BACKEND_PYTHON)" -c 'import json,sys; c=json.load(sys.stdin); print("\n".join(sorted({s.get("image") or c["name"]+"-"+n for n,s in c["services"].items() if s.get("build") or s.get("image")})))'); \
	   $(COMPOSE) --profile '*' pull --ignore-buildable; $(COMPOSE) --profile '*' build; \
	 fi; [[ -n $$images ]] || { echo 'ERROR: No configured images' >&2; exit 2; }; status=0; \
	 while IFS= read -r image; do [[ -n $$image ]] || continue; id=$$(docker image inspect --format '{{.Id}}' "$$image") || { status=1; continue; }; name=$$(printf '%s' "$$image" | tr '/:@' '___'); \
	 trivy image --image-src docker --scanners vuln --severity "$(IMAGE_SEVERITY)" --exit-code 1 "$$id" || status=1; \
	 trivy image --image-src docker --scanners secret --exit-code 1 "$$id" || status=1; \
	 trivy image --image-src docker --format cyclonedx --output "$(ARTIFACT_DIR)/$$name.sbom.json" "$$id" || status=1; done <<< "$$images"; exit $$status

_production-endpoints:
	@test "$$PRODUCTION_E2E_CONFIRM" = 1 || { echo 'Set PRODUCTION_E2E_CONFIRM=1 only for a disposable production-mode deployment' >&2; exit 2; }
	@for url in "$$PRODUCTION_BASE_URL" "$$PRODUCTION_API_URL"; do \
	  [[ $$url =~ ^https://(localhost|127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})$$ ]] && ((10#$${BASH_REMATCH[2]}<=65535)) || { echo 'Use explicit HTTPS loopback origins with ports and no credentials/path/query/fragment' >&2; exit 2; }; \
	done

_release-ready: _production-endpoints
	@[[ "$(POSTGRES_TEST_IMAGE)" =~ @sha256:[0-9a-f]{64}$$ && "$(REDIS_TEST_IMAGE)" =~ @sha256:[0-9a-f]{64}$$ ]] || { echo 'Release requires approved PostgreSQL and Redis digest references (set POSTGRES_TEST_IMAGE and REDIS_TEST_IMAGE)' >&2; exit 2; }
	@test -n "$$PREVIOUS_DB_REVISION" || { echo 'Set PREVIOUS_DB_REVISION to the last released revision; use base only for first release' >&2; exit 2; }
	@test -f "$$PREVIOUS_OPENAPI" || { echo 'Provide previous release OpenAPI artifact via PREVIOUS_OPENAPI' >&2; exit 2; }
	@[[ $$RELEASE_IMAGE_REF =~ @sha256:[0-9a-f]{64}$$ && -n $$RELEASE_CERT_IDENTITY ]] || { echo 'Release requires a CI-published image digest and approved signer identity' >&2; exit 2; }
	@test "$${AUDIT_LOAD_CONFIRM:-0}" = 1 || { echo 'Set AUDIT_LOAD_CONFIRM=1 for disposable load testing' >&2; exit 2; }


_production-check: _production-endpoints _test-ready _container-build
	@$(process_helpers); http_ok 10 "$$PRODUCTION_API_URL/health/live" && http_ok 10 "$$PRODUCTION_BASE_URL/" || { echo 'ERROR: Production test endpoints are not ready' >&2; exit 1; }
	@$(isolated_services); $(call alembic_run,upgrade head); $(call alembic_run,check); \
	 [[ $$RELEASE_IMAGE_REF =~ @sha256:[0-9a-f]{64}$$ ]]; image=$$(docker image inspect --format '{{.Id}}' "$$RELEASE_IMAGE_REF"); \
	 image_user=$$(docker image inspect --format '{{.Config.User}}' "$$image"); image_user=$${image_user%%:*}; [[ -n $$image_user && $$image_user != root && ! $$image_user =~ ^0+$$ ]] || { echo 'API image must run as non-root' >&2; exit 1; }; \
	 net=$$(docker network create --internal "blueprint-release-$${RANDOM}-$${BASHPID}"); docker network connect --alias postgres "$$net" "$$pg"; docker network connect --alias redis "$$net" "$$redis"; \
	 export APP_ENV=production DATABASE_URL=postgresql+asyncpg://blueprint_test:ephemeral_test_only@postgres:5432/blueprint_test REDIS_URL=redis://redis:6379/0 CELERY_BROKER_URL=redis://redis:6379/0 CELERY_RESULT_BACKEND=redis://redis:6379/0; \
	 export JWT_SECRET=$$("$(BACKEND_PYTHON)" -c 'import secrets; print(secrets.token_urlsafe(48))') COOKIE_SECURE=true RATE_LIMIT_FAIL_OPEN=false LOG_FORMAT=json FRONTEND_URL=https://localhost CORS_ALLOWED_ORIGINS=https://localhost ALLOWED_HOSTS=localhost,127.0.0.1 E2E_RELAX_RATE_LIMITS=false; \
	 api_container=$$(docker run -d --pull=never --network "$$net" -e APP_ENV -e DATABASE_URL -e REDIS_URL -e CELERY_BROKER_URL -e CELERY_RESULT_BACKEND -e JWT_SECRET -e JWT_ALGORITHM -e ACCESS_TOKEN_EXPIRE_MINUTES -e REFRESH_TOKEN_EXPIRE_DAYS -e COOKIE_SECURE -e RATE_LIMIT_FAIL_OPEN -e LOG_FORMAT -e FRONTEND_URL -e CORS_ALLOWED_ORIGINS -e ALLOWED_HOSTS -e E2E_RELAX_RATE_LIMITS -e HEALTH_READY_PUBLIC=true -e WORKER_HEALTH_REQUIRED=false -e CELERY_TASK_ALWAYS_EAGER=true -e AI_ENABLED=false -e RAG_ENABLED=false -e MEMORY_ENABLED=false "$$image"); \
	 end=$$((SECONDS+90)); ready=0; while ((SECONDS<end)); do if timeout 5 docker exec "$$api_container" python -c 'import urllib.request; [urllib.request.urlopen("http://127.0.0.1:8000/health/"+p,timeout=2).close() for p in ("live","ready")]' >/dev/null 2>&1; then ready=1; break; fi; sleep 1; done; \
	 mkdir -p "$(ARTIFACT_DIR)"; docker logs "$$api_container" >"$(ARTIFACT_DIR)/production-image.log" 2>&1; ((ready)) || { echo 'Production image readiness failed; inspect production-image.log' >&2; exit 1; }; \
	 docker exec -e PYTHONOPTIMIZE=0 "$$api_container" python -c 'import os; from backend.core.config import settings; assert os.getuid()!=0 and settings.is_production and settings.COOKIE_SECURE and not settings.RATE_LIMIT_FAIL_OPEN'; echo 'Production API image smoke passed'
	@cd frontend; export E2E_BASE_URL="$$PRODUCTION_BASE_URL" E2E_API_URL="$$PRODUCTION_API_URL" E2E_RELAX_RATE_LIMITS=false; \
	 for project in chromium firefox webkit; do args=(); if [[ $$project = chromium ]]; then args+=(--grep-invert "@(visual-regression|security-headers|accessibility|design-tokens)"); fi; env -u CI ./node_modules/.bin/playwright test --project="$$project" --workers=1 --forbid-only --retries=0 --reporter=line "$${args[@]}"; done
	@mkdir -p "$(ARTIFACT_DIR)"; cd frontend; export E2E_BASE_URL="$$PRODUCTION_BASE_URL" E2E_API_URL="$$PRODUCTION_API_URL" E2E_RELAX_RATE_LIMITS=false; \
	 for tag in visual-regression security-headers accessibility design-tokens; do \
	   PLAYWRIGHT_JUNIT_OUTPUT_FILE="$(ARTIFACT_DIR)/$$tag-junit.xml" env -u CI ./node_modules/.bin/playwright test --project=chromium --workers=1 --forbid-only --retries=0 --grep "@$$tag" --reporter=junit; \
	   "$(BACKEND_PYTHON)" -c 'import sys,xml.etree.ElementTree as E; cases=E.parse(sys.argv[1]).findall(".//testcase"); assert cases and all(c.find("skipped") is None and c.find("failure") is None and c.find("error") is None for c in cases), "Missing or skipped required browser regression"' "$(ARTIFACT_DIR)/$$tag-junit.xml"; \
	 done
	$(call require,zap-baseline.py)
	@mkdir -p "$(ARTIFACT_DIR)"; cd "$(ARTIFACT_DIR)" && zap-baseline.py -t "$$PRODUCTION_BASE_URL" -r zap-report.html -J zap-report.json
	$(call require,lighthouse)
	@mkdir -p "$(ARTIFACT_DIR)"; lighthouse "$$PRODUCTION_BASE_URL" --output=json --output-path="$(ARTIFACT_DIR)/lighthouse.json" --chrome-flags='--headless'; \
	 "$(BACKEND_PYTHON)" -c 'import json,sys; c=json.load(open(sys.argv[1]))["categories"]; assert c["performance"]["score"]>=0.8 and c["accessibility"]["score"]>=0.9, "Lighthouse budget failed"' "$(ARTIFACT_DIR)/lighthouse.json"

# Compatibility targets retain the public Makefile commands from earlier releases.
backend-sync: ## Install locked backend dependencies.
	cd backend && uv sync --locked --all-extras

backend-lock: ## Refresh the backend lockfile and dependency export.
	cd backend && uv lock
	cd backend && uv export --quiet --locked --no-dev --no-emit-project -o requirements.txt

backend-lock-check: ## Verify the backend lockfile.
	cd backend && uv lock --check

lint: ## Lint backend and frontend source.
	"$(VENV_BIN)/ruff" check backend
	cd frontend && npm run lint

format: ## Format backend source.
	"$(VENV_BIN)/ruff" format backend

check-types: ## Type-check frontend source.
	cd frontend && npm run typecheck

typecheck: ## Type-check backend source.
	cd backend && "$(VENV_BIN)/pyright" -p pyproject.toml

architecture-check: ## Validate backend and frontend architecture boundaries.
	$(call run_checks,architecture-check,_import-lint _architecture-policy _frontend-architecture)

_import-lint:
	"$(VENV_BIN)/lint-imports" --config .importlinter --no-cache

_architecture-policy:
	@"$(BACKEND_PYTHON)" -c "$$ARCHITECTURE_CODE"

api-contract-check: _frontend-api _openapi-contract ## Verify and validate the runtime OpenAPI contract.

coverage: test-backend ## Run backend tests with coverage.

security-audit: _security-check ## Run security scanners and frontend dependency audit.
	cd frontend && npm run audit

test-load: ## Run the existing k6 load scenario.
	$(call require,k6)
	k6 run k6/phase09.js

backup: ## Back up the configured PostgreSQL database.
	+$(MAKE) db ACTION=backup

restore: ## Restore into an explicitly confirmed disposable database.
	+$(MAKE) db ACTION=restore

test-backend: _fresh-artifacts _backend-test ## Run backend tests.

test-frontend: _fresh-artifacts _frontend-test ## Run frontend tests.

dead-code-frontend: ## Find unused frontend code.
	cd frontend && npm run knip

dead-code-backend: ## Find unused backend code.
	cd backend && "$(VENV_BIN)/vulture"

dead-code-production: ## Find unused production frontend code.
	cd frontend && npm run knip:production

dead-code-backend-strict: ## Find high-confidence unused backend code.
	cd backend && "$(VENV_BIN)/vulture" --min-confidence 100

dead-code: ## Find unused frontend/backend code and backend dependency issues.
	@status=0; $(MAKE_CMD) dead-code-frontend || status=1; $(MAKE_CMD) dead-code-backend || status=1; $(MAKE_CMD) dead-deps-backend || status=1; exit $$status

dead-deps-backend: ## Check Python dependency declarations using Deptry.
	@test -x "$(VENV_BIN)/deptry" || { echo 'ERROR: Deptry missing; run make backend-sync' >&2; exit 2; }
	@mkdir -p "$(ARTIFACT_DIR)"
	cd backend && "$(VENV_BIN)/deptry" . --json-output "$(ARTIFACT_DIR)/deptry.json"

# Scan production code independently so one stack cannot dilute the other stack's duplication rate.
# Initial policy: 5% duplicated lines, at least 5 lines and 50 tokens per clone.
duplicate-check: ## Enforce frontend and backend duplication budgets with jscpd.
	$(call run_checks,duplicate-check,_duplicate-frontend _duplicate-backend)

_duplicate-frontend:
	@test -x frontend/node_modules/.bin/jscpd || { echo 'ERROR: jscpd missing; run make install' >&2; exit 2; }
	@mkdir -p "$(ARTIFACT_DIR)"
	@frontend/node_modules/.bin/jscpd frontend/src --format typescript,tsx,javascript,jsx,css --cross-formats js-ts \
	 --ignore '**/*.test.*,**/*.spec.*,**/*.stories.*,**/__tests__/**,**/generated/**,**/node_modules/**,**/.vite/**,**/dist/**,**/coverage/**,**/storybook-static/**' --min-lines 5 --min-tokens 50 --threshold 5 \
	 --fail-on-empty --reporters console,json --report-name jscpd-frontend --output "$(ARTIFACT_DIR)"

_duplicate-backend:
	@test -x frontend/node_modules/.bin/jscpd || { echo 'ERROR: jscpd missing; run make install' >&2; exit 2; }
	@mkdir -p "$(ARTIFACT_DIR)"
	@frontend/node_modules/.bin/jscpd backend --format python \
	 --ignore '**/.venv/**,**/__pycache__/**,**/tests/**,**/test_*.py,**/*_test.py,**/alembic/versions/**,**/dist/**,**/build/**,**/coverage/**' \
	 --min-lines 5 --min-tokens 50 --threshold 5 --fail-on-empty --reporters console,json \
	 --report-name jscpd-backend --output "$(ARTIFACT_DIR)"

code-health: ## Generate an additional jscpd health dashboard (not a release gate).
	@test -x frontend/node_modules/.bin/jscpd || { echo 'ERROR: jscpd missing; run make install' >&2; exit 2; }
	@mkdir -p "$(ARTIFACT_DIR)/jscpd-health"
	frontend/node_modules/.bin/jscpd frontend/src backend --dashboard \
	 --format typescript,tsx,javascript,jsx,css,python \
	 --ignore '**/.venv/**,**/__pycache__/**,**/alembic/versions/**' \
	 --reporters console,json,html --output "$(ARTIFACT_DIR)/jscpd-health"

pylint-check: ## Analyze backend design and architectural weaknesses.
	@test -x "$(VENV_BIN)/pylint" || { echo 'ERROR: Pylint missing; run make backend-sync' >&2; exit 2; }
	cd backend && "$(VENV_BIN)/pylint" --rcfile=pyproject.toml --recursive=y .

.PHONY: _migration-check help doctor setup install update dev dev-storage-up dev-storage-check infra db \
  fix test check check-fast build clean release _host-versions _versions \
  _dev-config _local-ready _ports _db-check _db-migrate _db-backup _db-restore _backend-check \
  _fresh-artifacts _backend-unit _backend-migration _backend-integration _backend-worker \
  _backend-rag _backend-production _frontend-compile _frontend-pwa-check _frontend-perf-check \
  _frontend-storybook-build _frontend-unit _frontend-e2e \
  _frontend-check _infra-check _security-check _test-ready _backend-test _frontend-build _frontend-test _container-build \
  _release-ready _production-endpoints _production-check \
  backend-sync backend-lock backend-lock-check lint format check-types typecheck \
  architecture-check api-contract-check coverage \
  security-audit test-load backup restore test-backend test-frontend \
  dead-code-frontend dead-code-backend dead-code-production dead-code-backend-strict dead-code \
  dead-deps-backend duplicate-check code-health pylint-check \
  _backend-lock _backend-requirements _backend-ruff _backend-format _backend-type _backend-vulture \
  _frontend-lint _frontend-type _frontend-format _frontend-api _openapi-contract _frontend-knip \
  _compose-config _procfile-shellcheck _tracked-shellcheck _actionlint _zizmor _dockerfile-lint \
  _pip-audit _dependency-advisories _gitleaks-dir _gitleaks-staged _gitleaks-history \
  _font-license _python-licenses _license-scan _config-scan _sast \
  _import-lint _architecture-policy _duplicate-frontend _duplicate-backend

# Additional completed-feature quality gates.
.PHONY: _installed-dependencies _frontend-audit

_installed-dependencies:
	uv pip check --python "$(BACKEND_PYTHON)"

_frontend-audit:
	cd frontend && npm audit --audit-level=high
