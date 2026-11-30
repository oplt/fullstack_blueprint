from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class ConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_name: str = Field(min_length=1, max_length=160)
    bearer_token: SecretStr | None = Field(default=None, max_length=8192)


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
    approved: bool
    version: int = 1


class ConnectionView(BaseModel):
    id: str
    server_name: str
    available: bool
    status: str
    generation: int
    discovered_at: datetime | None
    last_checked_at: datetime | None
    error_code: str | None = None
    tools: list[ToolView]


class ToolConsent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool_ids: list[str] = Field(max_length=32)
    version: int = Field(ge=0)


class AuditView(BaseModel):
    action: str
    created_at: datetime
    metadata: dict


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
    approved: bool = False


class ServerConfigurationView(ServerConfigurationWrite):
    name: str
    revision: str | None
    source: Literal["environment", "database"]

    # Response does not expose a writable concurrency field.
    expected_revision: str | None = Field(
        default=None,
        exclude=True,
    )
