"""Structured logging, request correlation and handler configuration."""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import re
import time
import traceback
from contextvars import ContextVar, Token
from pathlib import Path
from uuid import uuid4

from opentelemetry.trace import get_current_span

from backend.core.config import settings
from backend.core.observability.daily_file import DailyFileHandler
from backend.core.observability.redaction import RedactingFilter, redact_message

_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)
_service_role = "app"


_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", re.ASCII)
TASK_CORRELATION_HEADER = "x-request-id"


def normalize_correlation_id(value: object) -> str:
    return value if isinstance(value, str) and _SAFE_ID.fullmatch(value) else str(uuid4())


def get_correlation_id() -> str | None:
    return _correlation_id.get()


def set_correlation_id(value: str | None) -> Token[str | None]:
    return _correlation_id.set(value)


def reset_correlation_id(token: Token[str | None]) -> None:
    _correlation_id.reset(token)


LOGGING_CONFIGURED_ATTR = "_generic_app_logging_configured"
_STREAM_FALLBACK_INTERVAL_SECONDS = 60


class SafeStreamHandler(logging.StreamHandler):
    """Keep diagnostic stream failures out of application code and stderr payloads."""

    def __init__(self) -> None:
        super().__init__()
        self._last_fallback = float("-inf")

    def handleError(self, record: logging.LogRecord) -> None:  # noqa: ARG002
        now = time.monotonic()
        if now - self._last_fallback < _STREAM_FALLBACK_INTERVAL_SECONDS:
            return
        self._last_fallback = now
        with contextlib.suppress(OSError):
            os.write(2, b"logging_console_degraded\n")


def resolve_log_file_path(path: str) -> Path:
    log_path = Path(path)
    if not log_path.is_absolute():
        backend_root = Path(__file__).resolve().parents[2]
        log_path = backend_root / log_path
    return log_path


def build_file_handler(log_file: Path) -> DailyFileHandler:
    return DailyFileHandler(log_file, settings.LOG_RETENTION_DAYS)


def _attach_handlers(root: logging.Logger) -> None:
    formatter = _build_formatter()

    def attach(handler: logging.Handler, name: str) -> None:
        handler.set_name(name)
        handler.setLevel(root.level)
        handler.setFormatter(formatter)
        handler.addFilter(CorrelationContextFilter())
        handler.addFilter(RedactingFilter())
        root.addHandler(handler)

    if settings.LOG_TO_CONSOLE:
        attach(SafeStreamHandler(), "generic_app.console")
    if settings.LOG_TO_FILE:
        path = resolve_log_file_path(settings.LOG_FILE_PATH)
        try:
            attach(build_file_handler(path), "generic_app.file")
        except OSError as exc:
            if not settings.LOG_TO_CONSOLE:
                attach(SafeStreamHandler(), "generic_app.console")
            logging.getLogger(__name__).warning(
                "logging_sink_degraded",
                extra={
                    "event": "logging_sink_degraded",
                    "operation": "file_setup",
                    "error_type": type(exc).__name__,
                },
            )
        else:
            logging.getLogger(__name__).info(
                "logging_sink_ready",
                extra={"event": "logging_sink_ready", "operation": "file", "outcome": "success"},
            )


class CorrelationContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        correlation_id = get_correlation_id()
        record.correlation_id = (
            correlation_id
            if isinstance(correlation_id, str) and _SAFE_ID.fullmatch(correlation_id)
            else "-"
        )
        record.service = _service_role
        span = get_current_span().get_span_context()
        if span.is_valid:
            record.trace_id = f"{span.trace_id:032x}"
            record.span_id = f"{span.span_id:016x}"
        return True


_EVENT_FIELDS = (
    "event",
    "operation",
    "outcome",
    "method",
    "route",
    "request_path",
    "status",
    "duration_ms",
    "queue_wait_ms",
    "time_to_first_token_ms",
    "audio_duration_ms",
    "queue_delay_ms",
    "process_cpu_ms",
    "process_peak_rss_bytes",
    "task_id",
    "analysis_run_id",
    "fencing_token",
    "model",
    "input_tokens",
    "output_tokens",
    "process_rss_bytes",
    "job_id",
    "recording_id",
    "queue",
    "stage",
    "attempt",
    "transcript_version",
    "retry_count",
    "error_type",
    "error_kind",
    "error_category",
    "provider",
    "service",
    "trace_id",
    "span_id",
)


def _event_fields(record: logging.LogRecord) -> dict:
    fields = {}
    for key in _EVENT_FIELDS:
        value = getattr(record, key, None)
        if isinstance(value, str):
            fields[key] = redact_message(value)[:256]
        elif isinstance(value, int) or (isinstance(value, float) and math.isfinite(value)):
            fields[key] = value
    return fields


class EventFormatter(logging.Formatter):
    converter = time.gmtime

    def formatException(self, ei) -> str:
        # Keep frame locations. Source lines, locals and exception messages may contain payloads.
        frames = traceback.walk_tb(ei[2])
        locations = [
            f"{Path(frame.f_code.co_filename).name}:{line} in {frame.f_code.co_name}"
            for frame, line in frames
        ]
        error_type = ei[0].__name__ if ei[0] is not None else "UnknownError"
        return redact_message(" | ".join([error_type, *locations[-24:]]))

    def formatMessage(self, record: logging.LogRecord) -> str:
        fields = _event_fields(record)
        suffix = " ".join(f"{key}={value}" for key, value in fields.items())
        return (super().formatMessage(record) + " " + suffix).rstrip()

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:  # noqa: ARG002
        seconds = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created))
        return f"{seconds}.{int(record.msecs):03d}Z"


class JsonFormatter(EventFormatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "process": record.process,
            "message": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", "-"),
            **_event_fields(record),
        }
        if record.exc_info and record.exc_info[0]:
            payload["exception_type"] = redact_message(record.exc_info[0].__name__)[:128]
            payload["stack"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True)


def _build_formatter() -> logging.Formatter:
    if settings.LOG_FORMAT.lower() == "json":
        return JsonFormatter()
    return EventFormatter(
        fmt=(
            "%(asctime)s %(levelname)s [%(name)s] [pid=%(process)d] "
            "[correlation_id=%(correlation_id)s] %(message)s"
        ),
    )


def _configure_external_loggers() -> None:
    server = logging.getLogger("uvicorn")
    for handler in list(server.handlers):
        formatter = handler.formatter
        if formatter is not None and type(formatter).__module__ == "uvicorn.logging":
            server.removeHandler(handler)
    server.propagate = True
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        if not any(isinstance(item, CorrelationContextFilter) for item in uvicorn_logger.filters):
            uvicorn_logger.addFilter(CorrelationContextFilter())
        if not any(isinstance(item, RedactingFilter) for item in uvicorn_logger.filters):
            uvicorn_logger.addFilter(RedactingFilter())
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    for name in ("httpx", "httpcore"):
        client_logger = logging.getLogger(name)
        client_logger.setLevel(logging.WARNING)
        if not any(isinstance(item, CorrelationContextFilter) for item in client_logger.filters):
            client_logger.addFilter(CorrelationContextFilter())
        if not any(isinstance(item, RedactingFilter) for item in client_logger.filters):
            client_logger.addFilter(RedactingFilter())


def setup_logging(*, force: bool = False, service: str | None = None) -> None:
    """Configure root logging once for API, workers, and scripts."""
    global _service_role  # noqa: PLW0603 - process role is selected at entry point
    if service is not None:
        _service_role = service
    root_logger = logging.getLogger()
    root_logger.setLevel(settings.LOG_LEVEL.upper())
    owned = [
        h for h in root_logger.handlers if h.name in {"generic_app.console", "generic_app.file"}
    ]
    if getattr(root_logger, LOGGING_CONFIGURED_ATTR, False) and owned and not force:
        for handler in owned:
            handler.setLevel(root_logger.level)
        return
    for handler in owned:
        root_logger.removeHandler(handler)
        handler.close()
    _attach_handlers(root_logger)
    _configure_external_loggers()
    setattr(root_logger, LOGGING_CONFIGURED_ATTR, True)
