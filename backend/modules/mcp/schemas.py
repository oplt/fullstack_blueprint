from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class ConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_name: str = Field(min_length=1, max_length=160)
    bearer_token: SecretStr | None = Field(default=None, max_length=8192)


class ServerView(BaseModel):
    name: str
    host: str
    auth: str


class ToolView(BaseModel):
    id: str
    name: str
    description: str
    approved: bool


class ConnectionView(BaseModel):
    id: str
    server_name: str
    available: bool
    discovered_at: datetime | None
    tools: list[ToolView]


class ToolConsent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool_ids: list[str] = Field(max_length=32)


class AuditView(BaseModel):
    action: str
    created_at: datetime
    metadata: dict
