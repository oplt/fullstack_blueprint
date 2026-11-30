"""Administrator-curated server catalog. No user-provided URLs or headers."""
import hashlib
import json
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from typing import Literal

from backend.core.config import settings
from backend.core.safe_http import validate_url


class Server(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    endpoint: str = Field(max_length=2048)
    enabled: bool = False
    transport: Literal["streamable_http"] = "streamable_http"
    auth: Literal["none", "bearer"] = "bearer"
    read_only_tools: frozenset[str] = Field(default_factory=frozenset, max_length=32)
    # Legacy configuration remains accepted but does not authorize any operation.
    tool_allowlist: frozenset[str] = frozenset()
    credential_ref: str | None = None

    @property
    def endpoint_hash(self) -> str:
        return hashlib.sha256(f"{self.endpoint}\0{self.auth}".encode()).hexdigest()


def enabled() -> bool:
    return bool(settings.AI_ENABLED and settings.AI_MCP_ENABLED and settings.INTEGRATIONS_ENABLED)


def servers() -> dict[str, Server]:
    if not enabled():
        return {}
    values = TypeAdapter(list[Server]).validate_json(settings.AI_MCP_SERVERS_JSON or "[]")
    if len(values) > 32 or len({v.name for v in values}) != len(values):
        raise ValueError("Invalid MCP server catalog")
    result = {}
    for value in values:
        if not value.enabled:
            continue
        if value.credential_ref:
            raise ValueError("Legacy credential_ref is not supported; create a personal connection")
        url = urlsplit(value.endpoint)
        if url.query or url.fragment:
            raise ValueError("MCP endpoints must not contain query strings or fragments")
        validate_url(value.endpoint, allowed_hosts=set(settings.AI_MCP_ALLOWED_HOSTS), require_allowlist=True)
        result[value.name] = value
    return result


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def tool_id(connection_id: str, descriptor: dict) -> str:
    return f"mcp_{connection_id.replace('-', '')}_{digest(descriptor)[:24]}"
