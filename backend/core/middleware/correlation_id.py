from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.core.observability.logging import (
    normalize_correlation_id,
    reset_correlation_id,
    set_correlation_id,
)

CORRELATION_ID_HEADER = "X-Correlation-ID"
REQUEST_ID_HEADER = "X-Request-ID"
REQUEST_ID_HEADERS = (CORRELATION_ID_HEADER, REQUEST_ID_HEADER)


class CorrelationIdMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        correlation_id = normalize_correlation_id(
            headers.get(CORRELATION_ID_HEADER) or headers.get(REQUEST_ID_HEADER)
        )
        scope.setdefault("state", {})["correlation_id"] = correlation_id

        async def attach_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                outgoing = MutableHeaders(scope=message)
                for header in REQUEST_ID_HEADERS:
                    outgoing[header] = correlation_id
            await send(message)

        token = set_correlation_id(correlation_id)
        try:
            await self.app(scope, receive, attach_headers)
        finally:
            reset_correlation_id(token)
