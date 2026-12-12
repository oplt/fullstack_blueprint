"""Celery worker logging and observability hooks."""

from __future__ import annotations

import contextlib
import logging
from time import perf_counter, time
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
    with contextlib.suppress(Exception):
        from backend.core.observability.worker_health import mark_worker_stopped  # noqa: PLC0415 - worker lifecycle

        mark_worker_stopped()


@celery_setup_logging.connect
def setup_worker_handlers(**_kwargs) -> None:
    setup_logging()


@worker_ready.connect
def configure_worker_logging(**_kwargs) -> None:
    with contextlib.suppress(Exception):
        from backend.core.observability.worker_health import mark_worker_ready  # noqa: PLC0415 - worker lifecycle

        mark_worker_ready()
    logger.info("Celery worker ready")


@heartbeat_sent.connect
def refresh_worker_health(**_kwargs) -> None:
    with contextlib.suppress(Exception):
        from backend.core.observability.worker_health import mark_worker_ready  # noqa: PLC0415 - worker lifecycle

        mark_worker_ready()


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
        request.log_context = (perf_counter(), set_correlation_id(correlation_id))

    enqueued_at = headers.get(ENQUEUED_AT_HEADER) or getattr(request, ENQUEUED_AT_HEADER, None)
    metrics = _safe_worker_metrics()
    if metrics is not None and enqueued_at is not None:
        with contextlib.suppress(Exception):
            delay = max(0.0, time() - float(enqueued_at))
            metrics.worker_task_queue_delay_seconds.labels(task=_task_label(task)).observe(delay)

    logger.debug(
        "job_start",
        extra={"event": "job_start", "operation": _task_label(task), "task_id": task_id},
    )


@task_postrun.connect
def log_task_complete(task_id=None, task=None, state=None, **_kwargs) -> None:
    if task_id is None:
        return
    context = getattr(getattr(task, "request", None), "log_context", None)
    started = context[0] if context else None
    duration_s = (perf_counter() - started) if started is not None else -1.0
    duration_ms = duration_s * 1000 if duration_s >= 0 else -1.0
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
