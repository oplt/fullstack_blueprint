import logging
from time import time
from types import SimpleNamespace

from backend.core.observability.logging import JsonFormatter, get_correlation_id
from backend.workers import logging_hooks


def test_worker_logs_queue_delay_cpu_and_peak_memory(caplog):
    task = SimpleNamespace(
        name="backend.workers.tasks.transcribe_speech_recording_task",
        request=SimpleNamespace(headers={"enqueued_at": time() - 2, "x-request-id": "request-1"}),
    )

    with caplog.at_level(logging.DEBUG, logger="backend.worker"):
        logging_hooks.log_task_start(task_id="job-1", task=task)
        logging_hooks.log_task_complete(task_id="job-1", task=task, state="SUCCESS")

    started = next(
        record for record in caplog.records if getattr(record, "event", None) == "job_start"
    )
    completed = next(
        record for record in caplog.records if getattr(record, "event", None) == "job_complete"
    )
    assert 1_000 <= started.queue_delay_ms <= 3_000
    assert completed.duration_ms >= 0
    assert completed.process_cpu_ms >= 0
    assert completed.process_peak_rss_bytes is None or completed.process_peak_rss_bytes > 0
    assert completed.process_rss_bytes is None or completed.process_rss_bytes > 0
    assert started.operation == task.name
    output = JsonFormatter().format(completed)
    assert '"process_cpu_ms"' in output
    assert '"process_peak_rss_bytes"' in output
    assert '"queue_delay_ms"' in JsonFormatter().format(started)
    assert get_correlation_id() is None
