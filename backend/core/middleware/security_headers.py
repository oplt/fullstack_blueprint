from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

from backend.core.config import settings


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        if settings.is_production and request.url.scheme != "https":
            return JSONResponse(status_code=400, content={"detail": "HTTPS is required"})

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if request.url.path.startswith("/api/"):
            permissions_policy = "camera=(), microphone=(), geolocation=()"
        else:
            # Frontend documents need same-origin microphone access for voice input.
            permissions_policy = "camera=(), microphone=(self), geolocation=()"
        response.headers["Permissions-Policy"] = permissions_policy
        response.headers["Content-Security-Policy"] = settings.content_security_policy
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"

        if settings.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        return response
