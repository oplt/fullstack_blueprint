"""Structured logging, request correlation and handler configuration."""

from __future__ import annotations

import json
import logging
import re
import time
import traceback
from contextvars import ContextVar, Token
from datetime import UTC, datetime, timedelta
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from uuid import uuid4

from opentelemetry.trace import get_current_span

from backend.core.config import settings
from backend.core.observability.redaction import RedactingFilter, redact_message

_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)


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


def resolve_log_file_path(path: str) -> Path:
    log_path = Path(path)
    if not log_path.is_absolute():
        backend_root = Path(__file__).resolve().parents[2]
        log_path = backend_root / log_path
    return log_path


def build_file_handler(log_file: Path) -> TimedRotatingFileHandler:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    handler = TimedRotatingFileHandler(
        filename=str(log_file),
        when="midnight",
        interval=1,
        backupCount=max(settings.LOG_RETENTION_DAYS, 1),
        encoding="utf-8",
        utc=True,
    )
    handler.suffix = "%Y-%m-%d"
    return handler


def cleanup_old_logs(log_file: Path, retention_days: int) -> int:
    """Delete rotated log files older than the retention window.

    Only removes files matching ``<log_file.name>.YYYY-MM-DD`` created by our handler.
    Returns the number of deleted files.
    """
    retention_days = max(retention_days, 1)

    log_dir = log_file.parent
    if not log_dir.exists():
        return 0

    cutoff_date = datetime.now(UTC).date() - timedelta(days=retention_days - 1)
    deleted = 0
    prefix = f"{log_file.name}."

    for path in log_dir.iterdir():
        if path == log_file or not path.is_file():
            continue
        if not path.name.startswith(prefix):
            continue

        date_token = path.name[len(prefix) :]
        try:
            rotated_date = datetime.strptime(date_token, "%Y-%m-%d").date()
        except ValueError:
            continue

        if rotated_date < cutoff_date:
            path.unlink(missing_ok=True)
            deleted += 1

    return deleted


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
        attach(logging.StreamHandler(), "generic_app.console")
    if settings.LOG_TO_FILE:
        path = resolve_log_file_path(settings.LOG_FILE_PATH)
        try:
            attach(build_file_handler(path), "generic_app.file")
            cleanup_old_logs(path, settings.LOG_RETENTION_DAYS)
        except OSError as exc:
            if not settings.LOG_TO_CONSOLE:
                attach(logging.StreamHandler(), "generic_app.console")
            logging.getLogger(__name__).warning(
                "file_logging_degraded error_type=%s", type(exc).__name__
            )
        else:
            logging.getLogger(__name__).info(
                "File logging enabled path=%s retention_days=%s", path, settings.LOG_RETENTION_DAYS
            )


class CorrelationContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = get_correlation_id() or "-"
        return True


_EVENT_FIELDS = (
    "event",
    "operation",
    "outcome",
    "method",
    "route",
    "status",
    "duration_ms",
    "task_id",
    "retry_count",
    "error_type",
    "error_kind",
    "provider",
)


def _event_fields(record: logging.LogRecord) -> dict:
    fields = {}
    for key in _EVENT_FIELDS:
        value = getattr(record, key, None)
        if isinstance(value, str):
            fields[key] = redact_message(value)[:256]
        elif isinstance(value, (int, float)):
            fields[key] = value
    span = get_current_span().get_span_context()
    if span.is_valid:
        fields.update(trace_id=f"{span.trace_id:032x}", span_id=f"{span.span_id:016x}")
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
        return " | ".join([error_type, *locations[-24:]])

    def formatMessage(self, record: logging.LogRecord) -> str:
        fields = _event_fields(record)
        fields.pop("event", None)
        suffix = " ".join(f"{key}={value}" for key, value in fields.items())
        return (super().formatMessage(record) + " " + suffix).rstrip()


class JsonFormatter(EventFormatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%SZ"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", "-"),
            **_event_fields(record),
        }
        if record.exc_info and record.exc_info[0]:
            payload["exception_type"] = record.exc_info[0].__name__
            payload["stack"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True)


def _build_formatter() -> logging.Formatter:
    if settings.LOG_FORMAT.lower() == "json":
        return JsonFormatter()
    return EventFormatter(
        fmt="%(asctime)s %(levelname)s [%(name)s] [correlation_id=%(correlation_id)s] %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
    )


def setup_logging(*, force: bool = False) -> None:
    """Configure root logging once for API, workers, and scripts."""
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

    server = logging.getLogger("uvicorn")
    server.handlers.clear()
    server.propagate = True
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    for name in ("httpx", "httpcore"):
        client_logger = logging.getLogger(name)
        client_logger.setLevel(logging.WARNING)
        if not any(isinstance(item, RedactingFilter) for item in client_logger.filters):
            client_logger.addFilter(RedactingFilter())

    setattr(root_logger, LOGGING_CONFIGURED_ATTR, True)
