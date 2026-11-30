"""MCP metadata only; credentials belong to the integrations module."""
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base


class McpConnection(Base):
    __tablename__ = "mcp_connections"
    __table_args__ = (UniqueConstraint("owner_id", "server_name", name="uq_mcp_owner_server"),)

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid4()))
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    integration_id: Mapped[str] = mapped_column(
        ForeignKey("tenant_integrations.id", ondelete="CASCADE"), unique=True
    )
    server_name: Mapped[str] = mapped_column(String(160))
    endpoint_hash: Mapped[str] = mapped_column(String(64))
    catalog: Mapped[list] = mapped_column(JSON, default=list)
    approved: Mapped[list] = mapped_column(JSON, default=list)
    discovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
