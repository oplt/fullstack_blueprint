from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base


def now():
    return datetime.now(UTC)


def uid():
    return str(uuid4())


class MessagingLink(Base):
    __tablename__ = "messaging_links"
    __table_args__ = (
        UniqueConstraint("provider", "address", name="uq_messaging_provider_address"),
        UniqueConstraint("user_id", "provider", name="uq_messaging_user_provider"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(16))
    address: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_inbound_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MessagingPair(Base):
    __tablename__ = "messaging_pairs"
    __table_args__ = (
        UniqueConstraint("user_id", "provider", name="uq_messaging_pair_user_provider"),
    )
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MessagingJob(Base):
    __tablename__ = "messaging_jobs"
    __table_args__ = (
        UniqueConstraint("provider", "event_key", name="uq_messaging_event"),
        Index("ix_messaging_job_queue", "status", "created_at"),
        Index("ix_messaging_job_link_time", "link_id", "created_at"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True, default=uid)
    link_id: Mapped[str] = mapped_column(ForeignKey("messaging_links.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(16))
    event_key: Mapped[str] = mapped_column(String(255))
    direction: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    reply: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="queued")
    provider_message_id: Mapped[str | None] = mapped_column(String(255))
    error: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
