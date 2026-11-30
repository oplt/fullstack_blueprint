"""Apply the central processing policy before every remote operation."""

from fastapi import HTTPException

from backend.core.processing_policy import (
    PolicyViolation,
    current_policy,
    ensure_external_tool_allowed,
)
from backend.modules.mcp.registry import enabled


def require_remote() -> None:
    if not enabled():
        raise HTTPException(404, "MCP is disabled")
    try:
        ensure_external_tool_allowed(current_policy(), "mcp", read_only=True)
    except PolicyViolation as exc:
        raise HTTPException(403, "External tools are disabled by processing policy") from exc
