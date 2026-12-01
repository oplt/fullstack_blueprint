from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base


def now():
    return datetime.now(UTC)


def uid():
    return str(uuid4())


class MessagingInstallation(Base):
    """Provider account installation owned by the deployment or an administrator.

    Credentials are encrypted with the dedicated messaging key. User phone
    links never carry provider credentials.
    """

    __tablename__ = "messaging_installations"
    __table_args__ = (
        Index(
            "uq_messaging_installation_remote_active",
            "provider",
            "remote_account_id",
            unique=True,
            postgresql_where=text("status != 'revoked'"),
        ),
        Index(
            "uq_messaging_installation_scope_active",
            "provider",
            "account_scope",
            unique=True,
            postgresql_where=text("status != 'revoked'"),
        ),
        Index("ix_messaging_installation_provider_status", "provider", "status"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    provider: Mapped[str] = mapped_column(String(16))
    owner_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    tenant_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    label: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    health_status: Mapped[str] = mapped_column(String(24), default="unknown")
    generation: Mapped[int] = mapped_column(Integer, default=1)
    account_scope: Mapped[str] = mapped_column(
        String(128), default="legacy", server_default="legacy"
    )
    encrypted_credentials: Mapped[str | None] = mapped_column(Text, nullable=True)
    remote_account_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    remote_account_hint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    webhook_secret_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    webhook_status: Mapped[str] = mapped_column(
        String(32), default="unknown", server_default="unknown"
    )
    last_webhook_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MessagingLink(Base):
    __tablename__ = "messaging_links"
    __table_args__ = (
        UniqueConstraint("user_id", "provider", name="uq_messaging_user_provider"),
        Index(
            "uq_messaging_provider_address_active",
            "provider",
            "address",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_messaging_link_installation_address", "installation_id", "address"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    installation_id: Mapped[str | None] = mapped_column(
        ForeignKey("messaging_installations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    installation_scope: Mapped[str] = mapped_column(
        String(128), default="legacy", server_default="legacy"
    )
    provider: Mapped[str] = mapped_column(String(16))
    address: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    generation: Mapped[int] = mapped_column(Integer, default=0)
    binding_epoch: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_inbound_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MessagingPair(Base):
    __tablename__ = "messaging_pairs"
    __table_args__ = (
        UniqueConstraint("user_id", "provider", name="uq_messaging_pair_user_provider"),
        Index("ix_messaging_pair_user_status", "user_id", "status"),
    )
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(16))
    installation_scope: Mapped[str] = mapped_column(
        String(128), default="legacy", server_default="legacy"
    )
    installation_id: Mapped[str | None] = mapped_column(
        ForeignKey("messaging_installations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    remote_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    remote_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    installation_generation: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    proof_received_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provider_event_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MessagingJob(Base):
    __tablename__ = "messaging_jobs"
    __table_args__ = (
        UniqueConstraint("installation_scope", "provider", "event_key", name="uq_messaging_event"),
        Index("ix_messaging_job_queue", "status", "created_at"),
        Index("ix_messaging_job_ready", "status", "next_attempt_at", "created_at"),
        Index("ix_messaging_job_lease", "status", "lease_expires_at"),
        Index("ix_messaging_job_link_time", "link_id", "created_at"),
        Index("ix_messaging_job_installation_time", "installation_id", "provider", "created_at"),
        Index(
            "uq_messaging_job_provider_correlation",
            "installation_scope",
            "provider",
            "provider_message_id",
            unique=True,
            postgresql_where=text("provider = 'whatsapp' AND provider_message_id IS NOT NULL"),
        ),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    link_id: Mapped[str] = mapped_column(ForeignKey("messaging_links.id", ondelete="CASCADE"))
    installation_id: Mapped[str | None] = mapped_column(
        ForeignKey("messaging_installations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    installation_scope: Mapped[str] = mapped_column(
        String(128), default="legacy", server_default="legacy"
    )
    binding_epoch: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    installation_generation: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    recipient_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    send_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    provider: Mapped[str] = mapped_column(String(16))
    event_key: Mapped[str] = mapped_column(String(255))
    direction: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    reply: Mapped[str | None] = mapped_column(Text)
    # pending -> generating -> ready_to_send -> sending -> accepted
    # Any failure path may end in failed/cancelled/uncertain.
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    claim_token: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    ai_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(255))
    delivery_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    provider_accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retry_after_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @property
    def binding_id(self) -> str:
        return f"{self.link_id}:{self.binding_epoch}"


class MessagingInbox(Base):
    """Durable per-event outcome used for dedupe and retry diagnosis.

    Content is intentionally not stored here so it can outlive message content
    cleanup while remaining useful for provider replays.
    """

    __tablename__ = "messaging_inbox"
    __table_args__ = (
        UniqueConstraint(
            "installation_scope", "provider", "event_key", name="uq_messaging_inbox_event"
        ),
        Index("ix_messaging_inbox_received", "received_at"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    provider: Mapped[str] = mapped_column(String(16))
    installation_scope: Mapped[str] = mapped_column(
        String(128), default="legacy", server_default="legacy"
    )
    installation_id: Mapped[str | None] = mapped_column(
        ForeignKey("messaging_installations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_key: Mapped[str] = mapped_column(String(255))
    outcome: Mapped[str] = mapped_column(String(24))
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    job_id: Mapped[str | None] = mapped_column(
        ForeignKey("messaging_jobs.id", ondelete="SET NULL"), nullable=True
    )
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MessagingReceipt(Base):
    __tablename__ = "messaging_receipts"
    __table_args__ = (
        UniqueConstraint(
            "installation_scope",
            "provider",
            "provider_message_id",
            "status",
            name="uq_messaging_receipt",
        ),
        Index("ix_messaging_receipt_message", "provider", "provider_message_id"),
        Index(
            "ix_messaging_receipt_unapplied",
            "installation_scope",
            "provider",
            "provider_message_id",
            postgresql_where=text("applied_at IS NULL"),
        ),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    provider: Mapped[str] = mapped_column(String(16))
    installation_scope: Mapped[str] = mapped_column(
        String(128), default="legacy", server_default="legacy"
    )
    installation_id: Mapped[str | None] = mapped_column(
        ForeignKey("messaging_installations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    provider_message_id: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32))
    event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    job_id: Mapped[str | None] = mapped_column(
        ForeignKey("messaging_jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, server_default=text("now()")
    )
