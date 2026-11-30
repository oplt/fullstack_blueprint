from datetime import datetime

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
    version: int | None = Field(default=None, ge=0)


class AuditView(BaseModel):
    action: str
    created_at: datetime
    metadata: dict
