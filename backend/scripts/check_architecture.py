"""Enforce backend layering and reject persistence from HTTP route adapters."""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
ROUTE_PATTERNS = {"router.py", "_router.py", "routes.py", "_routes.py"}
FORBIDDEN_IMPORT_PARTS = (".repository",)
FORBIDDEN_SQL_NAMES = {"select", "insert", "update", "delete", "text"}
FORBIDDEN_SESSION_METHODS = {
    "add",
    "add_all",
    "refresh",
    "scalars",
    "commit",
    "delete",
    "execute",
    "flush",
    "rollback",
    "scalar",
}
PYTHON_MODULE_NAME = re.compile(r"^[a-z][a-z0-9_]*\.py$")
MIN_CROSS_MODULE_PARTS = 3
TRANSPORT_INDEPENDENT_PROJECT_FILES = frozenset({"service.py", "permissions.py", "errors.py"})
ALLOWED_CROSS_MODULE_IMPORTS = {
    # AI recovery locks evaluation rows only after filtering by the latest
    # terminal delivery. Keep this join inside the bounded SKIP LOCKED query.
    "ai/jobs.py": frozenset(
        {
            "backend.modules.events.domain.DomainEvent",
            "backend.modules.events.models.OutboxEvent",
            "backend.modules.events.public.record_event",
            "backend.modules.events.public.latest_delivery_states",
        }
    ),
    "messaging/installations.py": frozenset(
        {"backend.modules.projects.permissions.SqlAlchemyProjectAccessPort"}
    ),
    "messaging/policies.py": frozenset(
        {"backend.modules.projects.permissions.SqlAlchemyProjectAccessPort"}
    ),
    # Exact seams used by the projects slice. The identity ORM join is a
    # persistence-level read model; route identity imports are auth adapters.
    "projects/repository.py": frozenset(
        {
            "backend.modules.identity.models.User",
            "backend.modules.identity.public.UserSummary",
            "backend.modules.identity.public.user_summary",
        }
    ),
    "projects/service.py": frozenset(
        {
            "backend.modules.calendar.cache.invalidate_calendar_cache",
            "backend.modules.identity.public.UserSummary",
            "backend.modules.identity.public.get_active_user",
            "backend.modules.notifications.public.record_in_app_notification",
        }
    ),
    "projects/router.py": frozenset(
        {
            "backend.modules.identity.dependencies.get_current_user",
            "backend.modules.identity.models.User",
            "backend.modules.identity.public.UserSummary",
            "backend.modules.identity.public.user_summary",
        }
    ),
    "projects/tools.py": frozenset(
        {
            "backend.modules.agents.contracts.ApprovalRequirement",
            "backend.modules.agents.contracts.ToolAuditPolicy",
            "backend.modules.agents.contracts.ToolDefinition",
            "backend.modules.agents.contracts.ToolExecutionContext",
            "backend.modules.agents.contracts.ToolExecutionDenied",
            "backend.modules.agents.contracts.ToolSideEffect",
            "backend.modules.agents.contracts.TypedToolRegistry",
            "backend.modules.identity.public.get_user",
        }
    ),
}


def _is_test_or_offline_path(path: Path) -> bool:
    relative = path.relative_to(BACKEND).parts
    return "tests" in relative or ("modules" in relative and "eval" in relative)


def dependency_boundary_violations(path: Path) -> list[str]:  # noqa: C901
    """Return import violations for a production module file."""
    if _is_test_or_offline_path(path):
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    relative = path.relative_to(BACKEND).parts
    violations: list[str] = []

    def check_import(module: str, lineno: int) -> None:
        if not module:
            return
        if relative[-1] == "domain.py" and module.partition(".")[0] in {
            "fastapi",
            "starlette",
            "sqlalchemy",
            "celery",
            "redis",
            "boto3",
            "openai",
            "anthropic",
        }:
            violations.append(f"{path.relative_to(ROOT)}:{lineno}: domain imports adapter {module}")
        if relative[0] == "core" and module.startswith("backend.modules"):
            violations.append(
                f"{path.relative_to(ROOT)}:{lineno}: core imports business module {module}"
            )
        if (
            relative[:2] == ("modules", "projects")
            and relative[-1] in TRANSPORT_INDEPENDENT_PROJECT_FILES
            and module.split(".", maxsplit=1)[0] in {"fastapi", "starlette"}
        ):
            violations.append(
                f"{path.relative_to(ROOT)}:{lineno}: application imports transport {module}"
            )
        if module.startswith("backend.tests") or module.startswith("backend.modules.rag.eval"):
            violations.append(
                f"{path.relative_to(ROOT)}:{lineno}: production code imports "
                f"test/eval module {module}"
            )
        if relative[-1] == "repository.py" and module.endswith(".router"):
            violations.append(
                f"{path.relative_to(ROOT)}:{lineno}: repository imports router {module}"
            )
        if "infrastructure" in relative and ".application" in module:
            violations.append(
                f"{path.relative_to(ROOT)}:{lineno}: infrastructure imports application {module}"
            )

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            check_import(node.module or "", node.lineno)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                check_import(alias.name, node.lineno)
    return violations


def naming_violations(path: Path) -> list[str]:
    if path.name == "__init__.py" or PYTHON_MODULE_NAME.fullmatch(path.name):
        return []
    return [f"{path.relative_to(ROOT)}: filename is not snake_case"]


def public_export_violations(path: Path) -> list[str]:
    """Public operation modules expose locally defined functions and DTOs explicitly."""
    tree = ast.parse(path.read_text())
    definitions = {
        node.name
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for node in tree.body:
        if not isinstance(node, ast.Assign) or not any(
            isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets
        ):
            continue
        if isinstance(node.value, (ast.Tuple, ast.List)) and all(
            isinstance(item, ast.Constant)
            and isinstance(item.value, str)
            and item.value in definitions
            for item in node.value.elts
        ):
            return []
    return [f"{path.relative_to(ROOT)}: public exports must name local definitions in __all__"]


def _import_targets(path: Path, tree: ast.AST) -> Iterator[tuple[str, int]]:
    """Yield absolute import targets, including relative and from-import aliases."""
    relative = path.relative_to(BACKEND / "modules")
    package = ["backend", "modules", *relative.parts[:-1]]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                module = ".".join([*package[: len(package) - node.level + 1], module]).strip(".")
            for alias in node.names:
                target = f"{module}.{alias.name}"
                yield target, node.lineno


def cross_module_boundary_violations(path: Path) -> list[str]:
    """Reject direct internal imports in slices with a migrated public interface."""
    relative = path.relative_to(BACKEND / "modules")
    source_module = relative.parts[0]

    allowed = ALLOWED_CROSS_MODULE_IMPORTS.get(relative.as_posix(), frozenset())
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    violations: list[str] = []
    for module, lineno in _import_targets(path, tree):
        parts = module.split(".")
        foreign = parts[:2] == ["backend", "modules"] and (
            len(parts) >= MIN_CROSS_MODULE_PARTS and parts[2] != source_module
        )
        if not foreign and parts[:2] != ["backend", "workers"]:
            continue
        if module in allowed or module in {
            "backend.modules.capabilities.CAPABILITY_REGISTRY",
            "backend.modules.capabilities.require_capability_enabled",
        }:
            continue
        violations.append(
            f"{path.relative_to(ROOT)}:{lineno}: internal cross-module import {module}"
        )
    return violations


def route_files() -> list[Path]:
    module_routes = (
        path
        for path in (BACKEND / "modules").rglob("*.py")
        if path.name in ROUTE_PATTERNS or path.name.endswith(("_routes.py", "_router.py"))
    )
    return sorted([*module_routes, BACKEND / "api" / "observability.py"])


def session_operations(tree: ast.AST) -> Iterator[ast.Call]:
    """Track annotated session parameters and simple local assignments within a handler."""
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        sessions = {
            arg.arg
            for arg in (*fn.args.args, *fn.args.kwonlyargs, *fn.args.posonlyargs)
            if (arg.annotation and re.search(r"\bAsyncSession\b", ast.unparse(arg.annotation)))
            or (not arg.annotation and arg.arg in {"db", "session"})
        }
        for node in sorted(ast.walk(fn), key=lambda n: getattr(n, "lineno", 0)):
            if (
                isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Name)
                and node.value.id in sessions
            ):
                sessions.update(t.id for t in node.targets if isinstance(t, ast.Name))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                receiver = node.func.value
                if (
                    isinstance(receiver, ast.Name)
                    and receiver.id in sessions
                    and node.func.attr in FORBIDDEN_SESSION_METHODS
                ):
                    yield node


def check_file(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    violations = [
        f"{path.relative_to(ROOT)}:{call.lineno}: direct session operation"
        for call in session_operations(tree)
    ]
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if any(part in module for part in FORBIDDEN_IMPORT_PARTS):
                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: imports {module}")
            if module == "sqlalchemy" and any(
                alias.name in FORBIDDEN_SQL_NAMES for alias in node.names
            ):
                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: imports SQL expression")
        elif isinstance(node, ast.Import):
            violations.extend(
                f"{path.relative_to(ROOT)}:{node.lineno}: imports {alias.name}"
                for alias in node.names
                if any(part in alias.name for part in FORBIDDEN_IMPORT_PARTS)
            )
    return violations


def main() -> int:
    files = route_files()
    production_files = sorted(
        path for path in (BACKEND / "modules").rglob("*.py") if not _is_test_or_offline_path(path)
    )
    violations = [
        violation for path in production_files for violation in dependency_boundary_violations(path)
    ]
    violations.extend(
        violation for path in production_files for violation in naming_violations(path)
    )
    violations.extend(
        violation
        for path in production_files
        if path.name == "public.py"
        for violation in public_export_violations(path)
    )
    observed = {
        f"{path.relative_to(BACKEND / 'modules')} {violation.rsplit(' ', 1)[1]}"
        for path in production_files
        for violation in cross_module_boundary_violations(path)
    }
    entries = (BACKEND / "scripts/module-imports.legacy").read_text().splitlines()
    recorded = set(entries)
    if entries != sorted(recorded):
        violations.append("Legacy module dependencies must be unique and sorted")
    violations.extend(f"New module dependency: {edge}" for edge in sorted(observed - recorded))
    violations.extend(f"Remove stale dependency: {edge}" for edge in sorted(recorded - observed))
    violations.extend(violation for path in files for violation in check_file(path))
    if violations:
        print("Route boundary violations detected:")
        print("\n".join(violations))
        return 1
    print(f"Architecture check passed ({len(files)} route adapters, {len(recorded)} legacy edges)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
