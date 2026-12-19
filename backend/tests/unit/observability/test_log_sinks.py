import json
import logging
import os
import subprocess
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from backend.core.observability.logging import (
    CorrelationContextFilter,
    EventFormatter,
    JsonFormatter,
    SafeStreamHandler,
    reset_correlation_id,
    resolve_log_file_path,
    set_correlation_id,
)
from backend.core.observability.redaction import RedactingFilter


def test_json_formatter_preserves_safe_worker_stage_fields():
    record = logging.LogRecord("worker", logging.INFO, __file__, 1, "speech_job_started", (), None)
    record.event = "speech_job_started"
    record.job_id = "job-1"
    record.recording_id = "recording-1"
    record.queue = "speech-meetings"
    record.stage = "transcribe"
    record.attempt = 2
    record.error_category = "timeout"

    payload = json.loads(JsonFormatter().format(record))
    assert {
        key: payload[key]
        for key in (
            "event",
            "job_id",
            "recording_id",
            "queue",
            "stage",
            "attempt",
            "error_category",
        )
    } == {
        "event": "speech_job_started",
        "job_id": "job-1",
        "recording_id": "recording-1",
        "queue": "speech-meetings",
        "stage": "transcribe",
        "attempt": 2,
        "error_category": "timeout",
    }


@pytest.mark.parametrize("formatter", [EventFormatter(fmt="%(message)s"), JsonFormatter()])
def test_sinks_strip_urls_control_characters_and_invalid_correlation(formatter):
    record = logging.LogRecord(
        "bad\nlogger",
        logging.ERROR,
        __file__,
        1,
        "provider failed https://example.com/private?q=private-canary\n"
        "Bearer secret-value user=private-user-id email=private@example.com",
        (),
        None,
    )
    record.event = "provider_failed"
    token = set_correlation_id("bad\ncorrelation")
    try:
        assert CorrelationContextFilter().filter(record)
        assert RedactingFilter().filter(record)
        output = formatter.format(record)
    finally:
        reset_correlation_id(token)
    assert "private-canary" not in output
    assert "private-user-id" not in output
    assert "private@example.com" not in output
    assert "secret-value" not in output
    assert "bad\n" not in output
    assert "bad\\n" not in output
    assert "[URL]" in output
    assert "provider_failed" in output


def test_console_failure_uses_safe_bounded_fallback(capfd):
    handler = SafeStreamHandler()
    handler.stream = SimpleNamespace(
        write=Mock(side_effect=OSError("private-canary")), flush=Mock()
    )
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactingFilter())
    record = logging.LogRecord("test", logging.ERROR, __file__, 1, "private-canary", (), None)
    handler.handle(record)
    handler.handle(record)
    assert capfd.readouterr().err == "logging_console_degraded\n"


@pytest.mark.parametrize("formatter", [EventFormatter(), JsonFormatter()])
def test_errors_keep_frames_without_sensitive_values(formatter):
    try:
        raise ValueError("private exception payload")
    except ValueError:
        record = logging.LogRecord(
            "test",
            logging.ERROR,
            __file__,
            1,
            "delivery\ninjected %s",
            ({"nested": {"cookie": "private session"}},),
            sys.exc_info(),
        )
    assert RedactingFilter().filter(record)
    output = formatter.format(record)
    assert "private" not in output
    assert "delivery\ninjected" not in output
    assert "ValueError" in output
    assert "test_log_sinks.py" in output


@pytest.mark.parametrize("formatter", [EventFormatter(), JsonFormatter()])
def test_source_stack_info_cannot_bypass_redaction(formatter):
    record = logging.LogRecord(
        "test",
        logging.WARNING,
        __file__,
        1,
        "safe_event",
        (),
        None,
        sinfo="Stack (most recent call last):\n  private-canary = customer_payload",
    )
    assert RedactingFilter().filter(record)
    assert "private-canary" not in formatter.format(record)


@pytest.mark.parametrize("template", ["safe_event %s", "safe_event %(content)s"])
def test_mapping_arguments_cannot_expose_payloads(template):
    # LogRecord collapses a sole nonempty dictionary argument into a mapping.
    record = logging.LogRecord(
        "test",
        logging.WARNING,
        __file__,
        1,
        template,
        ({"content": "private-canary"},),
        None,
    )
    assert RedactingFilter().filter(record)
    assert "private-canary" not in JsonFormatter().format(record)
    assert "safe_event" in record.getMessage()


def test_celery_task_received_keeps_allowlisted_identity_only():
    task_id = "12345678-1234-1234-1234-123456789abc"
    record = logging.LogRecord(
        "celery.worker.strategy",
        logging.INFO,
        __file__,
        1,
        "Task %(name)s[%(id)s] received: %(args)s",
        (
            {
                "name": "backend.workers.tasks.send_email_task",
                "id": task_id,
                "args": "private-canary",
            },
        ),
        None,
    )
    assert RedactingFilter().filter(record)
    assert "send_email_task" in record.getMessage()
    assert task_id in record.getMessage()
    assert "private-canary" not in record.getMessage()


def test_uvicorn_preformatted_lifespan_errors_cannot_bypass_redaction():
    # Starlette sends traceback.format_exc() as an ASGI lifespan failure message.
    try:
        raise RuntimeError("private-canary")
    except RuntimeError:
        message = traceback.format_exc()
    record = logging.LogRecord("uvicorn.error", logging.ERROR, __file__, 1, message, (), None)
    assert RedactingFilter().filter(record)
    output = JsonFormatter().format(record)
    assert "private-canary" not in output
    assert "asgi_lifespan_failed" in output


def test_api_and_worker_share_sinks_and_preserve_task_correlation(tmp_path):
    # Exercise process-global Uvicorn/Celery logging configuration outside pytest's log capture.
    logfile = tmp_path / "events.log"
    env = dict(
        os.environ,
        LOG_TO_CONSOLE="true",
        LOG_TO_FILE="true",
        LOG_FILE_PATH=str(logfile),
        LOG_LEVEL="INFO",
        LOG_FORMAT="json",
        CELERY_BROKER_URL="memory://",
        CELERY_RESULT_BACKEND="cache+memory://",
        CELERY_TASK_ALWAYS_EAGER="false",
        REDIS_URL="redis://127.0.0.1:1/0",
    )
    result = subprocess.run(  # noqa: S603 - fixed in-process broker smoke script
        [sys.executable, "-c", _WORKER_SMOKE],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=40,
    )
    for output in (result.stderr, logfile.read_text()):
        assert "private-canary" not in output
        records = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
        assert sum(r["message"] == "sink_probe" for r in records) == 1
        assert not any(r["message"] == "debug_probe" for r in records)
        requests = [r for r in records if r.get("event") == "request_complete"]
        assert sorted((r["correlation_id"], r["outcome"]) for r in requests) == [
            ("http-failure", "failed"),
            ("http-success", "success"),
        ]
        assert all(r["duration_ms"] >= 0 and r["route"] == "/smoke" for r in requests)
        assert not any(r["message"] == "Exception in ASGI application" for r in records)
        outcomes = [
            r for r in records if r.get("event") in {"job_failed", "job_retry", "job_complete"}
        ]
        assert sorted((r["correlation_id"], r["outcome"]) for r in outcomes) == [
            ("first", "failure"),
            ("first", "retry"),
            ("second", "success"),
        ]
        failed = next(r for r in outcomes if r["outcome"] == "failure")
        assert failed["retry_count"] == 1 and failed["duration_ms"] >= 0
    assert (
        resolve_log_file_path("logs/logs.txt")
        == Path(__file__).resolve().parents[3] / "logs/logs.txt"
    )


def test_uvicorn_startup_failure_reaches_sink_without_exception_payload():
    script = """
import asyncio
from uvicorn import Config
from uvicorn.lifespan.on import LifespanOn
from backend.api.main import app
from backend.api import lifecycle

async def unavailable():
    raise RuntimeError('private-canary')

lifecycle.ping_redis = unavailable
lifecycle.settings.STORAGE_BUCKET = ''
server = LifespanOn(Config(app, lifespan='on', log_config=None))
asyncio.run(server.startup())
assert server.startup_failed
"""
    env = dict(
        os.environ,
        LOG_TO_CONSOLE="true",
        LOG_TO_FILE="false",
        LOG_FORMAT="json",
        RAG_ENABLED="false",
        MEMORY_ENABLED="false",
        MESSAGING_ENABLED="false",
        STT_ENABLED="false",
        AI_MCP_ENABLED="false",
        STORAGE_BUCKET="",
    )
    result = subprocess.run(  # noqa: S603 - fixed lifespan smoke script, no external I/O
        [sys.executable, "-c", script],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert "private-canary" not in result.stderr
    records = [json.loads(line) for line in result.stderr.splitlines() if line.startswith("{")]
    failures = [r for r in records if r.get("event") == "application_lifecycle_failed"]
    assert len(failures) == 1
    assert failures[0]["exception_type"] == "RuntimeError"
    assert failures[0]["operation"] == "startup" and "lifecycle.py" in failures[0]["stack"]


_WORKER_SMOKE = """
import asyncio
import logging
from threading import Event
from types import SimpleNamespace
from celery.contrib.testing.worker import start_worker
from celery.signals import task_postrun
from backend.api.main import app
from backend.core.middleware.correlation_id import CorrelationIdMiddleware
from backend.core.middleware.request_logging import RequestLoggingMiddleware
from backend.core.observability.logging import (
    setup_logging, set_correlation_id, reset_correlation_id, get_correlation_id,
)
from backend.workers.async_dispatch import run_async_in_sync_context
from backend.workers.celery_app import celery_app

setup_logging()
setup_logging(force=True)
setup_logging()
logging.getLogger('backend.test').info('sink_probe')
logging.getLogger('backend.test').debug('debug_probe')

async def endpoint(scope, receive, send):
    scope['route'] = SimpleNamespace(path='/smoke')
    if scope['path'] == '/failure':
        raise RuntimeError('private-canary')
    await send({'type': 'http.response.start', 'status': 200, 'headers': []})
    await send({'type': 'http.response.body', 'body': b''})

async def request(path, identifier):
    async def send(message):
        pass
    scope = {'type': 'http', 'method': 'GET', 'path': path,
             'headers': [(b'x-request-id', identifier.encode())]}
    try:
        await CorrelationIdMiddleware(RequestLoggingMiddleware(endpoint))(scope, None, send)
    except RuntimeError:
        assert path == '/failure'
        logging.getLogger('uvicorn.error').error('Exception in ASGI application', exc_info=True)
    assert get_correlation_id() is None

async def requests():
    await asyncio.gather(request('/success', 'http-success'), request('/failure', 'http-failure'))

asyncio.run(requests())
finished = {name: Event() for name in ('first', 'second')}
@task_postrun.connect
def completed(task_id, state, **kwargs):
    if state in ('SUCCESS', 'FAILURE'):
        finished[task_id.removeprefix('job-')].set()

@celery_app.task(bind=True, default_retry_delay=0)
def probe(self):
    async def correlation():
        return get_correlation_id()
    assert run_async_in_sync_context(correlation()) == self.request.id.removeprefix('job-')
    if self.request.id == 'job-first':
        if self.request.retries == 0:
            raise self.retry(countdown=0)
        raise ValueError('private-canary')
    return 'private-canary'

with start_worker(celery_app, pool='threads', concurrency=2, perform_ping_check=False):
    for identifier in finished:
        token = set_correlation_id(identifier)
        probe.apply_async(task_id='job-' + identifier)
        reset_correlation_id(token)
    assert all(event.wait(12) for event in finished.values())
"""
