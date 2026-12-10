import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from backend.core.observability.logging import EventFormatter, JsonFormatter, resolve_log_file_path
from backend.core.observability.redaction import RedactingFilter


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
        OBSERVABILITY_ENABLED="false",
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


_WORKER_SMOKE = """
import logging
from threading import Event
from celery.contrib.testing.worker import start_worker
from celery.signals import task_postrun
from backend.api.main import app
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
