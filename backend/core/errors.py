from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError

from backend.core.api_contracts import problem_response
from backend.core.middleware.correlation_id import REQUEST_ID_HEADERS


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def request_validation_error_handler(request: Request, exc: RequestValidationError):
        return problem_response(
            request,
            status=422,
            title="Request validation failed",
            detail="Request validation failed",
            errors=[
                {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
                for error in exc.errors()
            ],
        )

    @app.exception_handler(ValueError)
    async def value_error_handler(request: Request, exc: ValueError):
        return problem_response(
            request,
            status=400,
            title="Bad request",
            detail=str(exc),
        )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        return problem_response(
            request,
            status=exc.status_code,
            title="HTTP error",
            detail=str(exc.detail),
            headers=exc.headers,
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, _exc: Exception):
        return problem_response(
            request,
            status=500,
            headers={key: request.state.correlation_id for key in REQUEST_ID_HEADERS}
            if getattr(request.state, "correlation_id", None)
            else None,
            title="Internal server error",
            detail="Internal server error",
        )
