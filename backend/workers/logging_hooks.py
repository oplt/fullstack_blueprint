"""Celery worker logging and observability hooks."""

from __future__ import annotations

import contextlib
import logging
import math
import sys
from time import perf_counter, process_time, time
from typing import Any

from celery.signals import (
    before_task_publish,
    heartbeat_sent,
    task_failure,
    task_postrun,
    task_prerun,
    task_retry,
    worker_process_shutdown,
    worker_ready,
    worker_shutdown,
)
from celery.signals import (
    setup_logging as celery_setup_logging,
)

from backend.core.config import settings
from backend.core.observability.logging import (
    TASK_CORRELATION_HEADER,
    get_correlation_id,
    normalize_correlation_id,
    reset_correlation_id,
    set_correlation_id,
    setup_logging,
)

logger = logging.getLogger("backend.worker")

ENQUEUED_AT_HEADER = "enqueued_at"
_worker_hostname: str | None = None
_worker_queues: tuple[str, ...] = ()


def _process_peak_rss_bytes() -> int | None:
    try:
        from resource import RUSAGE_SELF, getrusage  # noqa: PLC0415 - not available on Windows
    except ImportError:
        return None
    peak = getrusage(RUSAGE_SELF).ru_maxrss
    return int(peak if sys.platform == "darwin" else peak * 1024)


def _process_rss_bytes() -> int | None:
    try:
        with open("/proc/self/statm") as statm:
            resident_pages = int(statm.read().split()[1])
        from os import sysconf  # noqa: PLC0415 - Linux-only process metric

        return resident_pages * int(sysconf("SC_PAGE_SIZE"))
    except (OSError, ValueError, IndexError):
        return None


def _task_label(task: Any) -> str:
    name = getattr(task, "name", None) or "unknown"
    return str(name)[-80:]


def _safe_worker_metrics():
    try:
        from backend.core.observability import prometheus_metrics as m  # noqa: PLC0415 - optional metrics

        return m
    except Exception:
        return None


@worker_process_shutdown.connect
@worker_shutdown.connect
def close_worker_runtime(**_kwargs) -> None:
    from backend.workers.async_dispatch import shutdown_background_runtime  # noqa: PLC0415 - worker lifecycle

    shutdown_background_runtime()


@worker_shutdown.connect
def clear_worker_health(**_kwargs) -> None:
    with contextlib.suppress(Exception):
        from backend.core.observability.worker_health import mark_worker_stopped  # noqa: PLC0415 - worker lifecycle

        mark_worker_stopped(hostname=_worker_hostname)


@celery_setup_logging.connect
def setup_worker_handlers(**_kwargs) -> None:
    setup_logging(service="worker")


@worker_ready.connect
def configure_worker_logging(sender=None, **_kwargs) -> None:
    global _worker_hostname, _worker_queues  # noqa: PLW0603 - worker lifecycle state
    _worker_hostname = getattr(sender, "hostname", None)
    task_consumer = getattr(sender, "task_consumer", None)
    _worker_queues = tuple(queue.name for queue in getattr(task_consumer, "queues", ()))
    with contextlib.suppress(Exception):
        from backend.core.observability.worker_health import mark_worker_ready  # noqa: PLC0415 - worker lifecycle

        mark_worker_ready(hostname=_worker_hostname, queues=_worker_queues)
    logger.info("Celery worker ready queues=%s", ",".join(_worker_queues))


@heartbeat_sent.connect
def refresh_worker_health(**_kwargs) -> None:
    with contextlib.suppress(Exception):
        from backend.core.observability.worker_health import mark_worker_ready  # noqa: PLC0415 - worker lifecycle

        mark_worker_ready(hostname=_worker_hostname, queues=_worker_queues)


@before_task_publish.connect
def attach_correlation_and_enqueue_time(
    _sender: Any = None,
    headers: dict[str, Any] | None = None,
    **_kwargs: Any,
) -> None:
    """Stamp correlation id + enqueue wall time onto Celery message headers."""
    if headers is None:
        return
    headers[TASK_CORRELATION_HEADER] = normalize_correlation_id(
        headers.get(TASK_CORRELATION_HEADER) or get_correlation_id()
    )
    headers.setdefault(ENQUEUED_AT_HEADER, time())
    # Celery includes these representations in monitoring events and worker diagnostics.
    headers.update(argsrepr="[REDACTED]", kwargsrepr="[REDACTED]")


@task_prerun.connect
def log_task_start(task_id=None, task=None, **_kwargs) -> None:
    if task_id is None:
        return
    headers = getattr(getattr(task, "request", None), "headers", None) or {}
    if not isinstance(headers, dict):
        headers = {}
    request = getattr(task, "request", None)
    correlation_id = normalize_correlation_id(headers.get(TASK_CORRELATION_HEADER))
    # Celery's request object belongs to this invocation, including nested eager tasks.
    if request is not None:
        request.log_context = (perf_counter(), set_correlation_id(correlation_id), process_time())

    enqueued_at = headers.get(ENQUEUED_AT_HEADER) or getattr(request, ENQUEUED_AT_HEADER, None)
    metrics = _safe_worker_metrics()
    queue_delay_s = None
    if enqueued_at is not None:
        with contextlib.suppress(Exception):
            delay = max(0.0, time() - float(enqueued_at))
            if math.isfinite(delay):
                queue_delay_s = min(delay, 7 * 24 * 60 * 60)
                if metrics is not None:
                    metrics.worker_task_queue_delay_seconds.labels(task=_task_label(task)).observe(
                        queue_delay_s
                    )

    logger.info(
        "job_start",
        extra={
            "event": "job_start",
            "operation": _task_label(task),
            "task_id": task_id,
            "queue_delay_ms": round(queue_delay_s * 1000, 2) if queue_delay_s is not None else None,
        },
    )


@task_postrun.connect
def log_task_complete(task_id=None, task=None, state=None, **_kwargs) -> None:
    if task_id is None:
        return
    context = getattr(getattr(task, "request", None), "log_context", None)
    started = context[0] if context else None
    duration_s = (perf_counter() - started) if started is not None else -1.0
    duration_ms = duration_s * 1000 if duration_s >= 0 else -1.0
    process_cpu_ms = round((process_time() - context[2]) * 1000, 2) if context else None
    peak_rss_bytes = _process_peak_rss_bytes() if context else None
    rss_bytes = _process_rss_bytes() if context else None
    label = _task_label(task)
    state_label = str(state or "UNKNOWN")

    metrics = _safe_worker_metrics()
    if metrics is not None and duration_s >= 0:
        with contextlib.suppress(Exception):
            metrics.worker_task_duration_seconds.labels(task=label, state=state_label).observe(
                duration_s
            )
            metrics.worker_tasks_total.labels(task=label, state=state_label).inc()

    try:
        if state not in {"RETRY", "FAILURE"}:
            level = (
                logging.INFO
                if state == "SUCCESS" and duration_ms < settings.SLOW_JOB_MS
                else logging.WARNING
            )
            logger.log(
                level,
                "job_complete",
                extra={
                    "event": "job_complete",
                    "operation": label,
                    "task_id": task_id,
                    "duration_ms": round(duration_ms, 2),
                    "process_cpu_ms": process_cpu_ms,
                    "process_peak_rss_bytes": peak_rss_bytes,
                    "process_rss_bytes": rss_bytes,
                    "outcome": state_label.lower(),
                },
            )
    finally:
        if context and task is not None:
            reset_correlation_id(context[1])
            del task.request.log_context


@task_failure.connect
def log_task_failure(sender=None, task_id=None, exception=None, traceback=None, **_kwargs) -> None:
    context = getattr(getattr(sender, "request", None), "log_context", None)
    logger.error(
        "job_failed",
        extra={
            "event": "job_failed",
            "operation": _task_label(sender),
            "outcome": "failure",
            "task_id": task_id,
            "error_type": type(exception).__name__,
            "retry_count": getattr(getattr(sender, "request", None), "retries", 0),
            "duration_ms": round((perf_counter() - context[0]) * 1000, 2) if context else None,
            "process_cpu_ms": round((process_time() - context[2]) * 1000, 2) if context else None,
            "process_peak_rss_bytes": _process_peak_rss_bytes() if context else None,
        },
        exc_info=(type(exception), exception, traceback)
        if isinstance(exception, BaseException)
        else None,
    )


@task_retry.connect
def log_task_retry(request=None, **_kwargs) -> None:
    logger.warning(
        "job_retry",
        extra={
            "event": "job_retry",
            "operation": getattr(request, "task", "unknown"),
            "outcome": "retry",
            "retry_count": getattr(request, "retries", 0),
            "task_id": getattr(request, "id", None),
        },
    )
    metrics = _safe_worker_metrics()
    if metrics is not None:
        with contextlib.suppress(Exception):
            metrics.worker_task_retries_total.labels(
                task=str(getattr(request, "task", "unknown"))[-80:]
            ).inc()
