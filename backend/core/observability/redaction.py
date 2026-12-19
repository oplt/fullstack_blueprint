"""Redact sensitive values from log messages."""

from __future__ import annotations

import logging
import re
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID


def redact_message(message: str) -> str:
    # Drop the remainder of credential-bearing fields, including nested/quoted values.
    message = message[:4096]
    message = re.sub(r"(?i)(api\.telegram\.org/bot)[^/\s\"]+", r"\1[REDACTED]", message)
    message = re.sub(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s@]+@", r"\1[REDACTED]@", message)
    message = re.sub(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s]+", "[URL]", message)
    message = re.sub(
        r"(?i)\b(user(?:_id)?|email|phone|source_message)\s*=\s*[^\s,;]+",
        r"\1=[REDACTED]",
        message,
    )
    message = re.sub(r"(?i)\bbearer\s+\S+", "Bearer [REDACTED]", message)
    message = re.sub(
        r"""(?is)(?<![\w.-])([\w.-]*(?:password|secret|token|api[_-]?key|authorization|cookie)[\w.-]*["']?\s*[:=]).*""",
        r"\1[REDACTED]",
        message,
    )
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", " ", message)


def redact_url(url: str) -> str:
    parts = urlsplit(url)
    if not parts.netloc or "@" not in parts.netloc:
        return url
    credentials, host = parts.netloc.rsplit("@", 1)
    if ":" in credentials:
        username = credentials.split(":", 1)[0]
        netloc = f"{username}:***@{host}"
    else:
        netloc = f"***@{host}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def _redact_celery_task_received(record: logging.LogRecord) -> None:
    context = record.args
    task_name = str(context.get("name", ""))
    task_id = str(context.get("id", ""))
    if not re.fullmatch(r"backend\.workers\.tasks\.[A-Za-z0-9_]+", task_name):
        task_name = "[REDACTED]"
    try:
        task_id = str(UUID(task_id))
    except (ValueError, TypeError):
        task_id = "[REDACTED]"
    record.msg = f"celery_task_received task={task_name} task_id={task_id}"
    record.args = ()


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if (
            record.name == "uvicorn.error"
            and record.exc_info
            and getattr(record.exc_info[1], "_request_failure_logged", False)
        ):
            return False
        # Celery trace templates can interpolate entire task results, args and exceptions.
        if record.name == "celery.app.trace" and isinstance(record.args, dict):
            context = record.args
            # Signal handlers report routine outcomes with allowlisted fields.
            if (
                ("return_value" in context or "exc" in context)
                and not context.get("internal")
                and context.get("description") != "rejected"
            ):
                return False
            record.msg = "celery_task_event"
            record.args = ()
        if record.name == "celery.worker.strategy" and isinstance(record.args, dict):
            _redact_celery_task_received(record)
        if isinstance(record.args, tuple):
            record.args = tuple(
                type(arg).__name__
                if isinstance(arg, BaseException)
                else "[REDACTED]"
                if isinstance(arg, (dict, list, bytes))
                else arg
                for arg in record.args
            )
        elif isinstance(record.args, dict):
            # A sole dict is normalized by LogRecord before filters run. Keep
            # template keys only; the payload's keys and values are untrusted.
            keys = re.findall(r"%\(([^)]+)\)", str(record.msg))
            record.args = dict.fromkeys(keys, "[REDACTED]") if keys else ("[REDACTED]",)
        record.exc_text = None
        # stack_info contains source lines, unlike our sanitized exception frames.
        record.stack_info = None
        try:
            message = record.getMessage()
        except Exception:
            message = "[unformattable log record]"
        if record.name == "uvicorn.error" and (
            "Traceback (most recent call last)" in message or "Exception Group Traceback" in message
        ):
            # Starlette sends lifespan failures as preformatted source/payload text.
            # The application lifecycle boundary owns the sanitized exception frames.
            message = "asgi_lifespan_failed"
            record.event = "asgi_lifespan_failed"
        record.msg = redact_message(message)
        record.args = ()
        record.name = redact_message(record.name)[:128]
        return True
