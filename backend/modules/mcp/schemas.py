from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from backend.modules.mcp.registry import ReadToolPolicy


class ConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_name: str = Field(min_length=1, max_length=160)
    bearer_token: SecretStr | None = Field(default=None, max_length=8192)
    # UX label only; never an authorization or account identity.
    label: str | None = Field(default=None, max_length=120)
    reconnect_connection_id: str | None = Field(default=None, min_length=1, max_length=128)


class CredentialUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bearer_token: SecretStr | None = Field(default=None, max_length=8192)


class ServerView(BaseModel):
    name: str
    host: str
    auth: str
    display_name: str | None = None
    description: str = ""
    setup_url: str | None = None
    capabilities: list[str] = Field(default_factory=list)


class ToolView(BaseModel):
    id: str
    name: str
    description: str
    input_schema: dict
    output_schema: dict | None = None
    fingerprint: str
    approved: bool
    executable: bool = Field(
        default=False,
        description="Eligible with current connection, credentials, scopes and model schema; "
        "execution also requires approval.",
    )
    eligible_reason: str | None = None
    version: int = 1
    policy: ReadToolPolicy = Field(default_factory=ReadToolPolicy)


class ConnectionView(BaseModel):
    id: str
    server_name: str
    available: bool
    status: str
    generation: int
    discovered_at: datetime | None
    last_checked_at: datetime | None
    error_code: str | None = None
    label: str | None = None
    owner_scope: Literal["personal", "organization"] = "personal"
    granted_scopes: list[str] = Field(default_factory=list)
    tools: list[ToolView]


class ToolConsent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool_ids: list[str] = Field(max_length=32)
    version: int = Field(ge=0)


class AuditView(BaseModel):
    action: str
    created_at: datetime
    metadata: dict


class AuditPage(BaseModel):
    items: list[AuditView]
    next_cursor: str | None = None


class ConnectionPage(BaseModel):
    items: list[ConnectionView]
    next_cursor: str | None = None


class ServerConfigurationWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(min_length=1, max_length=2048)
    display_name: str | None = Field(default=None, max_length=120)
    description: str = Field(default="", max_length=500)

    auth: Literal["bearer", "none"] = "bearer"
    transport: Literal["streamable_http"] = "streamable_http"

    enabled: bool = False

    read_only_tools: list[str] = Field(
        default_factory=list,
        max_length=32,
    )

    read_tool_policies: dict[str, ReadToolPolicy] = Field(default_factory=dict, max_length=32)

    capabilities: list[str] = Field(
        default_factory=list,
        max_length=16,
    )

    setup_url: str | None = Field(default=None, max_length=2048)
    expected_revision: str | None = Field(default=None, max_length=36)


class ServerRevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: str | None = Field(max_length=36)


class ServerDiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str = Field(min_length=1, max_length=2048)
    auth: Literal["none", "bearer"] = "bearer"
    bearer_token: SecretStr | None = Field(default=None, max_length=8192)


class DiscoveredTool(BaseModel):
    name: str
    description: str
    input_schema: dict
    output_schema: dict | None = None
    fingerprint: str | None = None
    approved: bool = False


class ServerConfigurationView(ServerConfigurationWrite):
    name: str
    endpoint: str = Field(max_length=2048)
    revision: str | None
    source: Literal["environment", "database"]
    status: Literal["available", "disabled", "invalid"] = "disabled"

    # Response does not expose a writable concurrency field.
    expected_revision: str | None = Field(
        default=None,
        exclude=True,
    )
