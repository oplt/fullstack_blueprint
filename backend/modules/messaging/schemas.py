from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from .providers import Provider


class Channel(BaseModel):
    provider: Provider
    configured: bool
    linked: bool
    address_hint: str | None = None
    last_inbound_at: datetime | None = None


class PairRequest(BaseModel):
    provider: Provider


class PairResponse(BaseModel):
    command: str
    destination: str
    expires_at: datetime


class SendRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    provider: Provider
    text: str = Field(min_length=1, max_length=1800)
    request_id: str = Field(pattern=r"^[a-fA-F0-9-]{36}$")


class JobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    provider: Provider
    direction: str
    status: str
    text: str
    reply: str | None
    error: str | None
    created_at: datetime
