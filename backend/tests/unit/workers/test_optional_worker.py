import ast
import inspect
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import pytest
from backend.modules.ai.jobs import queue_evaluation_run
from backend.modules.memory.jobs import queue_turn_memory_extraction
from backend.modules.notifications.jobs import queue_email
from backend.modules.rag.jobs import queue_document_cleanup, queue_document_indexing
from backend.workers.async_dispatch import (
    dispatch_background_job,
    dispatch_background_sync_job,
    resolve_celery_task,
)

_BACKEND_ROOT = next(
    parent for parent in Path(__file__).resolve().parents if parent.name == "backend"
)
_ASYNC_DISPATCH_NAMES = {
    "queue_evaluation_run",
    "queue_turn_memory_extraction",
    "queue_email",
    "queue_document_indexing",
    "queue_document_cleanup",
    "dispatch_background_job",
}


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _unawaited_dispatch_calls() -> list[str]:
    """Return ``file:line`` for dispatch calls that are not directly awaited."""
    offenders: list[str] = []
    for path in _BACKEND_ROOT.rglob("*.py"):
        if "__pycache__" in path.parts or ".venv" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        parents = {
            child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if _call_name(node) not in _ASYNC_DISPATCH_NAMES:
                continue
            if not isinstance(parents.get(node), ast.Await):
                rel = path.relative_to(_BACKEND_ROOT.parent)
                offenders.append(f"{rel}:{node.lineno}")
    return offenders


class OptionalWorkerTests(TestCase):
    pytestmark = pytest.mark.worker

    def test_async_dispatch_import_does_not_load_celery_app(self) -> None:
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; import backend.workers.async_dispatch; "
                "assert 'backend.workers.celery_app' not in sys.modules",
            ],
            check=True,
            capture_output=True,
            text=True,
        )

    def test_eager_mode_does_not_import_celery_tasks(self) -> None:
        with (
            patch("backend.workers.async_dispatch.settings.CELERY_TASK_ALWAYS_EAGER", True),
            patch("backend.workers.async_dispatch.import_module") as import_module,
        ):
            self.assertIsNone(resolve_celery_task("send_email_task"))

        import_module.assert_not_called()

    def test_queue_mode_resolves_task_lazily(self) -> None:
        task = object()
        with (
            patch("backend.workers.async_dispatch.settings.CELERY_TASK_ALWAYS_EAGER", False),
            patch(
                "backend.workers.async_dispatch.import_module",
                return_value=SimpleNamespace(send_email_task=task),
            ) as import_module,
        ):
            self.assertIs(resolve_celery_task("send_email_task"), task)

        import_module.assert_called_once_with("backend.workers.tasks")

    def test_queue_mode_requires_worker_task(self) -> None:
        with (
            patch("backend.workers.async_dispatch.settings.CELERY_TASK_ALWAYS_EAGER", False),
            self.assertRaisesRegex(RuntimeError, "Celery worker extra is required"),
        ):
            dispatch_background_sync_job(
                target=lambda: None,
                kwargs={},
                celery_task=None,
                celery_kwargs={},
                queue="default",
                job_name="test",
            )

    def test_dispatch_entrypoints_are_coroutine_functions(self) -> None:
        for func in (
            queue_evaluation_run,
            queue_turn_memory_extraction,
            queue_email,
            queue_document_indexing,
            queue_document_cleanup,
            dispatch_background_job,
        ):
            self.assertTrue(
                inspect.iscoroutinefunction(func),
                f"{func.__module__}.{func.__name__} must be async",
            )

    def test_every_dispatch_call_is_awaited(self) -> None:
        offenders = _unawaited_dispatch_calls()
        self.assertEqual(offenders, [], f"Un-awaited dispatch calls: {offenders}")
