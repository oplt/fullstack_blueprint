import logging
from http import HTTPStatus
from time import perf_counter

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.core.config import settings

logger = logging.getLogger("backend.request")
_PROBES = {"/health/live", "/health/ready", "/health/workers", "/health/version", "/metrics"}


class RequestLoggingMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = perf_counter()
        status = 500

        async def capture_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture_status)
        except Exception as exc:
            self._record(scope, started, status, exc)
            raise
        else:
            self._record(scope, started, status, None)

    @staticmethod
    def _record(scope: Scope, started: float, status: int, exc: Exception | None) -> None:
        duration = round((perf_counter() - started) * 1000, 2)
        route = getattr(scope.get("route"), "path", "<unmatched>")
        if exc or status >= HTTPStatus.INTERNAL_SERVER_ERROR:
            level, outcome = logging.ERROR, "failed"
        elif status >= HTTPStatus.BAD_REQUEST:
            level, outcome = logging.WARNING, "rejected"
        elif duration >= settings.SLOW_REQUEST_MS:
            level, outcome = logging.WARNING, "success"
        elif scope["path"] in _PROBES:
            level, outcome = logging.DEBUG, "success"
        else:
            level, outcome = logging.INFO, "success"
        logger.log(
            level,
            "request_complete",
            extra={
                "event": "request_complete",
                "method": scope["method"],
                "route": route,
                "status": status,
                "duration_ms": duration,
                "outcome": outcome,
            },
            exc_info=exc,
        )
        if exc is not None and logger.isEnabledFor(level):
            exc._request_failure_logged = True
