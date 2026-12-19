import ast
import inspect
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import pytest
from backend.core.config import settings
from backend.modules.ai.jobs import queue_evaluation_run
from backend.modules.memory.jobs import queue_turn_memory_extraction
from backend.modules.notifications.jobs import queue_email
from backend.modules.rag.jobs import queue_document_cleanup, queue_document_indexing
from backend.workers.async_dispatch import (
    dispatch_background_job,
    dispatch_background_sync_job,
    resolve_celery_task,
)
from backend.workers.celery_app import celery_app
from backend.workers.run_worker import main as run_worker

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

    def test_task_events_follow_configuration(self) -> None:
        self.assertEqual(
            celery_app.conf.worker_send_task_events, settings.CELERY_TASK_EVENTS_ENABLED
        )
        self.assertEqual(celery_app.conf.task_send_sent_event, settings.CELERY_TASK_EVENTS_ENABLED)

    def test_long_running_and_maintenance_tasks_use_separate_queues(self) -> None:
        routes = {
            "recover_ai_evaluations_task": settings.CELERY_MAINTENANCE_QUEUE,
            "publish_outbox_events_task": settings.CELERY_MAINTENANCE_QUEUE,
            "index_rag_document_task": settings.CELERY_RAG_QUEUE,
            "build_rag_embedding_index_task": settings.CELERY_RAG_QUEUE,
            "run_ai_evaluation_task": settings.CELERY_AI_BATCH_QUEUE,
            "extract_turn_memories_task": settings.CELERY_AI_BATCH_QUEUE,
        }
        for task_name, expected_queue in routes.items():
            with self.subTest(task=task_name):
                route = celery_app.amqp.router.route({}, f"backend.workers.tasks.{task_name}")
                self.assertEqual(route["queue"].name, expected_queue)

    def test_worker_consumes_meeting_speech_queue(self) -> None:
        with patch("backend.workers.run_worker.celery_app.worker_main") as worker_main:
            run_worker()

        args = worker_main.call_args.args[0]
        queues = args[args.index("--queues") + 1].split(",")
        self.assertIn(settings.CELERY_SPEECH_MEETINGS_QUEUE, queues)

    def test_isolated_worker_profiles_use_only_their_queues(self) -> None:
        cases = {
            "general": {settings.CELERY_TASK_DEFAULT_QUEUE, settings.CELERY_EMAIL_QUEUE},
            "maintenance": {settings.CELERY_MAINTENANCE_QUEUE},
            "rag": {settings.CELERY_RAG_QUEUE},
            "ai-batch": {settings.CELERY_AI_BATCH_QUEUE},
            "speech": {
                settings.CELERY_SPEECH_INTERACTIVE_QUEUE,
                settings.CELERY_SPEECH_TRANSCRIBE_QUEUE,
            },
            "speech-interactive": {settings.CELERY_SPEECH_INTERACTIVE_QUEUE},
            "speech-batch": {settings.CELERY_SPEECH_TRANSCRIBE_QUEUE},
            "meeting-speech": {settings.CELERY_SPEECH_MEETINGS_QUEUE},
            "meeting-analysis": {settings.CELERY_MEETING_ANALYSIS_QUEUE},
        }
        for profile, expected in cases.items():
            with (
                self.subTest(profile=profile),
                patch("backend.workers.run_worker.celery_app.worker_main") as worker_main,
            ):
                run_worker(["--profile", profile])
                args = worker_main.call_args.args[0]
                self.assertEqual(set(args[args.index("--queues") + 1].split(",")), expected)
                self.assertRegex(args[args.index("--hostname") + 1], rf"^{profile}-\d+@%h$")
                self.assertEqual(args[args.index("--concurrency") + 1], "1")

    def test_worker_accepts_explicit_hostname_and_concurrency(self) -> None:
        with patch("backend.workers.run_worker.celery_app.worker_main") as worker_main:
            run_worker(
                [
                    "--profile",
                    "meeting-analysis",
                    "--hostname",
                    "analysis-2@host",
                    "--concurrency",
                    "2",
                ]
            )

        args = worker_main.call_args.args[0]
        self.assertEqual(args[args.index("--hostname") + 1], "analysis-2@host")
        self.assertEqual(args[args.index("--concurrency") + 1], "2")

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
