from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from backend.core.schemas import RequestModel


class ApiKeyCreateRequest(RequestModel):
    name: str = Field(min_length=2, max_length=255)
    scopes: list[str] = Field(default_factory=list, max_length=32)
    expires_at: datetime | None = None
    rate_limit_per_minute: int = Field(default=60, ge=1, le=100_000)


class ApiKeyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    key_prefix: str
    last_used_at: datetime | None
    revoked_at: datetime | None
    scopes: list[str]
    expires_at: datetime | None
    rate_limit_per_minute: int
    created_at: datetime


class ApiKeyCreateResponse(ApiKeyResponse):
    plaintext_key: str


class ApiKeyRotateRequest(RequestModel):
    expires_at: datetime | None = None
    rate_limit_per_minute: int = Field(default=60, ge=1, le=100_000)


class WebhookEndpointCreate(RequestModel):
    target_url: HttpUrl
    description: str | None = None
    events: list[str] = Field(default_factory=list)


class WebhookEndpointUpdate(RequestModel):
    target_url: HttpUrl | None = None
    description: str | None = None
    events: list[str] | None = None
    is_active: bool | None = None


class WebhookEndpointResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    target_url: str
    description: str | None
    is_active: bool
    events: list[str]
    last_tested_at: datetime | None
    last_response_status: int | None
    created_at: datetime
    updated_at: datetime


class WebhookEndpointCreateResponse(WebhookEndpointResponse):
    signing_secret: str


class WebhookTestResponse(BaseModel):
    delivered: bool
    status_code: int | None = None
    response_preview: str | None = None
    error: str | None = None
