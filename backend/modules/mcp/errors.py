"""Stable, sanitized classifications at the MCP transport boundary."""

from enum import StrEnum

import httpx
from fastapi import HTTPException


class McpErrorKind(StrEnum):
    AUTH_REQUIRED = "auth_required"
    FORBIDDEN = "forbidden"
    REVIEW_REQUIRED = "review_required"
    STALE_CATALOG = "stale_catalog"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    REMOTE_TOOL_ERROR = "remote_tool_error"
    PROTOCOL_ERROR = "protocol_error"
    UNAVAILABLE = "unavailable"
    INVALID_ARGUMENTS = "invalid_arguments"


_ERRORS = {
    McpErrorKind.AUTH_REQUIRED: (409, "Reconnect to authorize this MCP account"),
    McpErrorKind.FORBIDDEN: (403, "MCP provider denied this request"),
    McpErrorKind.REVIEW_REQUIRED: (409, "Review and reauthorize this MCP account"),
    McpErrorKind.STALE_CATALOG: (409, "MCP tools changed; refresh and review approvals"),
    McpErrorKind.RATE_LIMITED: (429, "MCP is busy; try again shortly"),
    McpErrorKind.TIMEOUT: (504, "MCP operation timed out"),
    McpErrorKind.REMOTE_TOOL_ERROR: (502, "MCP tool reported a failure"),
    McpErrorKind.PROTOCOL_ERROR: (502, "MCP provider returned an unsupported response"),
    McpErrorKind.UNAVAILABLE: (503, "MCP is temporarily unavailable"),
    McpErrorKind.INVALID_ARGUMENTS: (422, "MCP tool arguments did not pass validation"),
}

_STATUS_KINDS = {
    401: McpErrorKind.AUTH_REQUIRED,
    403: McpErrorKind.FORBIDDEN,
    429: McpErrorKind.RATE_LIMITED,
    503: McpErrorKind.UNAVAILABLE,
    504: McpErrorKind.TIMEOUT,
}
HTTP_SERVER_ERROR_MIN = 500
HTTP_SERVER_ERROR_MAX = 600


class McpFailure(HTTPException):
    def __init__(self, reason: McpErrorKind) -> None:
        self.reason = reason
        status, message = _ERRORS[reason]
        headers = {"X-MCP-Error": reason.value}
        if reason == McpErrorKind.RATE_LIMITED:
            headers["Retry-After"] = "1"
        super().__init__(status, message, headers)


def remote_error(  # noqa: C901, PLR0911
    error: Exception,
) -> McpFailure | HTTPException:
    if isinstance(error, McpFailure):
        return error
    if isinstance(error, ExceptionGroup):
        errors = [remote_error(child) for child in error.exceptions]
        guard = next((e for e in errors if not isinstance(e, McpFailure)), None)
        if guard is not None:
            return guard
        failures = [e for e in errors if isinstance(e, McpFailure)]
        if not failures:
            return errors[0]
        return next((e for e in failures if e.reason != McpErrorKind.PROTOCOL_ERROR), failures[0])
    if isinstance(error, HTTPException):
        # Authorization/policy failures from pre-session guards are not remote
        # protocol errors; they must keep their status and detail.
        return error
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        if status in _STATUS_KINDS:
            return McpFailure(_STATUS_KINDS[status])
        if HTTP_SERVER_ERROR_MIN <= status < HTTP_SERVER_ERROR_MAX:
            return McpFailure(McpErrorKind.UNAVAILABLE)
        return McpFailure(McpErrorKind.PROTOCOL_ERROR)
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return McpFailure(McpErrorKind.TIMEOUT)
    if isinstance(
        error,
        (httpx.ConnectError, httpx.ReadError, httpx.WriteError, httpx.PoolTimeout),
    ):
        return McpFailure(McpErrorKind.UNAVAILABLE)
    if isinstance(error, httpx.RemoteProtocolError):
        return McpFailure(McpErrorKind.PROTOCOL_ERROR)
    if isinstance(error, httpx.NetworkError):
        return McpFailure(McpErrorKind.UNAVAILABLE)
    return McpFailure(McpErrorKind.PROTOCOL_ERROR)
