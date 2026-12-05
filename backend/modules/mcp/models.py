"""MCP metadata only; credentials belong to the integrations module."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base


class McpConnection(Base):
    """One remote MCP account of one owner scope (personal user or organization).

    Exactly one of ``owner_id`` / ``organization_id`` is set (XOR). A personal
    connection is a user's own account; an organization connection is owned by
    the organization and managed by its owner/admin members. Connections and
    credentials remain 1:1 through the unique ``integration_id``.
    """

    __tablename__ = "mcp_connections"
    __table_args__ = (
        CheckConstraint(
            "(owner_id IS NULL) <> (organization_id IS NULL)",
            name="ck_mcp_owner_scope",
        ),
        Index(
            "uq_mcp_personal_server_account",
            "owner_id",
            "server_name",
            "provider_account_id",
            unique=True,
            postgresql_where=text("owner_id IS NOT NULL"),
        ),
        Index(
            "uq_mcp_organization_server_account",
            "organization_id",
            "server_name",
            "provider_account_id",
            unique=True,
            postgresql_where=text("organization_id IS NOT NULL"),
        ),
        Index("ix_mcp_owner_status_page", "owner_id", "status", "created_at", "id"),
        Index(
            "ix_mcp_organization_status_page",
            "organization_id",
            "status",
            "created_at",
            "id",
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid4()))
    owner_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    organization_id: Mapped[str | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    integration_id: Mapped[str] = mapped_column(
        ForeignKey("tenant_integrations.id", ondelete="CASCADE"), unique=True
    )
    server_name: Mapped[str] = mapped_column(String(160))
    # Stable per-account discriminator: a verified provider subject once OAuth
    # lands (MCP-B01), a generated connection key for manual bearer tokens.
    provider_account_id: Mapped[str] = mapped_column(String(128))
    # UX label only; never an authorization or account identity.
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    endpoint_hash: Mapped[str] = mapped_column(String(64))
    catalog: Mapped[list] = mapped_column(JSON, default=list)
    approved: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(
        String(32), default="pending", server_default="pending", index=True
    )
    generation: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    health_attempt: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    discovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class McpServerConfiguration(Base):
    __tablename__ = "mcp_server_configurations"

    name: Mapped[str] = mapped_column(
        String(80),
        primary_key=True,
    )

    configuration: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
    )

    revision: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
    )

    updated_by: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
