from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .providers import Provider, ProviderCredentials

JobStatus = Literal[
    "pending",
    "generating",
    "ready_to_send",
    "sending",
    "accepted",
    "failed",
    "uncertain",
    "cancelled",
]
Direction = Literal["inbound", "outbound"]
InstallationScope = Literal["deployment", "personal", "organization"]
MIN_BINDING_ID_LENGTH = 3
MAX_BINDING_ID_LENGTH = 128


class InstallationOption(BaseModel):
    id: str
    label: str


class Channel(BaseModel):
    binding_id: str | None = None
    delivery_allowed: bool = True
    provider: Provider
    configured: bool
    linked: bool
    address_hint: str | None = None
    last_inbound_at: datetime | None = None
    window_open: bool | None = None
    installation_hint: str | None = None
    installation_id: str | None = None
    installation_health: str | None = None
    installation_webhook_status: str | None = None
    installation_webhook_stale: bool = False
    installation_operation_status: str | None = None
    installation_last_checked_at: datetime | None = None
    installation_last_webhook_at: datetime | None = None
    link_status: str = "unlinked"
    installations: list[InstallationOption] = Field(default_factory=list)


class PairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Provider
    installation_id: str | None = None


class PairResponse(BaseModel):
    pair_id: str
    command: str
    destination: str
    expires_at: datetime


PairStatus = Literal["pending", "pending_confirmation", "consumed", "expired", "cancelled"]


class PairView(BaseModel):
    pair_id: str
    provider: Provider
    status: PairStatus
    expires_at: datetime
    remote_address_hint: str | None = None
    remote_name: str | None = None


class SendRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    provider: Provider
    text: str = Field(min_length=1, max_length=1800)
    request_id: UUID
    binding_id: str = Field(min_length=MIN_BINDING_ID_LENGTH, max_length=MAX_BINDING_ID_LENGTH)


class JobResponse(BaseModel):
    binding_id: str | None = None
    installation_id: str | None = None
    parent_job_id: str | None = None
    model_config = ConfigDict(from_attributes=True)
    id: str
    provider: Provider
    direction: Direction
    status: JobStatus
    text: str
    reply: str | None
    error: str | None
    delivery_status: str | None = None
    provider_message_id: str | None = None
    created_at: datetime
    provider_accepted_at: datetime | None = None
    delivered_at: datetime | None = None
    read_at: datetime | None = None


class ResendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    binding_id: str = Field(min_length=MIN_BINDING_ID_LENGTH, max_length=MAX_BINDING_ID_LENGTH)
    acknowledge_duplicate: bool


class MessagePage(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    items: list[JobResponse]
    next_cursor: str | None = None


class IngestionResult(BaseModel):
    accepted: int
    ignored: int
    invalid: int
    duplicates: int
    throttled: int
    receipts: int


class _CredentialInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_token: SecretStr | None = Field(default=None, max_length=512)
    telegram_webhook_secret: SecretStr | None = Field(default=None, max_length=256)
    whatsapp_token: SecretStr | None = Field(default=None, max_length=4096)
    whatsapp_phone_id: str | None = Field(default=None, max_length=64)
    whatsapp_app_secret: SecretStr | None = Field(default=None, max_length=512)
    whatsapp_verify_token: SecretStr | None = Field(default=None, max_length=256)
    whatsapp_graph_version: str | None = Field(default=None, max_length=16)
    whatsapp_display_number: str | None = Field(default=None, max_length=64)

    def to_credentials(self) -> ProviderCredentials:
        def value(field: SecretStr | None) -> str:
            return field.get_secret_value() if field is not None else ""

        return ProviderCredentials(
            telegram_token=value(self.telegram_token),
            telegram_webhook_secret=value(self.telegram_webhook_secret),
            whatsapp_token=value(self.whatsapp_token),
            whatsapp_phone_id=self.whatsapp_phone_id or "",
            whatsapp_app_secret=value(self.whatsapp_app_secret),
            whatsapp_verify_token=value(self.whatsapp_verify_token),
            whatsapp_graph_version=self.whatsapp_graph_version or "",
            whatsapp_display_number=self.whatsapp_display_number or "",
        )


class InstallationCreate(_CredentialInput):
    provider: Provider
    label: str = Field(default="", max_length=120)
    telegram_bot_username: str | None = Field(default=None, max_length=128)
    scope: InstallationScope = "deployment"
    organization_id: str | None = Field(default=None, max_length=64)
    project_id: str | None = Field(default=None, max_length=64)
    allow_text: bool = True


class InstallationRotate(_CredentialInput):
    expected_generation: int | None = Field(default=None, ge=1)


class InstallationView(BaseModel):
    webhook_status: str = "unknown"
    last_webhook_at: datetime | None = None
    webhook_observed_generation: int | None = None
    operation_status: str | None = None
    operation_error: str | None = None
    callback_url: str | None = None
    id: str
    provider: Provider
    label: str
    status: str
    health_status: str
    generation: int
    scope: InstallationScope = "deployment"
    organization_id: str | None = None
    project_id: str | None = None
    allow_text: bool = True
    remote_account_hint: str | None = None
    webhook_secret_configured: bool
    webhook_path: str
    last_checked_at: datetime | None = None
    created_at: datetime
    error_code: str | None = None


class InstallationTestResult(BaseModel):
    healthy: bool
    error_code: str | None = None


class WebhookView(BaseModel):
    callback_url: str | None
    status: str
    last_event_at: datetime | None
    error_code: str | None = None
    generation: int | None = None
    observed_generation: int | None = None
    operation_status: str | None = None
    operation_error: str | None = None


class ProviderHealth(BaseModel):
    provider: Provider
    credential_status: str
    webhook_status: str
    linked: bool
    window_open: bool | None = None
    selected_installation_id: str | None = None
    webhook_stale: bool = False
    operation_status: str | None = None
    last_checked_at: datetime | None = None
    last_webhook_at: datetime | None = None


class MessagingHealth(BaseModel):
    enabled: bool
    whatsapp_rollout_acknowledged: bool = False
    resend_enabled: bool = False
    cancel_enabled: bool = False
    worker_healthy: bool
    installations: int
    degraded_reasons: list[str] = Field(default_factory=list)
    processing_policy_allowed: bool = False
    local_inference_ready: bool = False
    oldest_queue_seconds: int = 0
    providers: list[ProviderHealth] = Field(default_factory=list)
