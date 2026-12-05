from datetime import UTC, datetime
from uuid import uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base


class MemoryAuditLog(Base):
    __tablename__ = "memory_audit_logs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    agent_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    run_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    project_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    operation: Mapped[str] = mapped_column(String(32), index=True)
    external_memory_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    memory_level: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    memory_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_ref: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )


class MemoryExtractionReceipt(Base):
    """Content-free replay protection, removed with its owner."""

    __tablename__ = "memory_extraction_receipts"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    source_key: Mapped[str] = mapped_column(String(64), primary_key=True)


class MemoryRegistry(Base):
    __tablename__ = "memory_registry"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_memory_registry_owner"),
        UniqueConstraint("supersedes_external_id", name="uq_memory_registry_predecessor"),
        CheckConstraint("version >= 1", name="ck_memory_registry_version_positive"),
        CheckConstraint(
            "supersedes_external_id IS NULL OR supersedes_external_id <> external_memory_id",
            name="ck_memory_registry_no_self_version",
        ),
        Index("ix_memory_registry_management", "user_id", "created_at", "id"),
        Index(
            "ix_memory_registry_expiry_due",
            "expires_at",
            "id",
            postgresql_where=text(
                "status IN ('active', 'pending_confirmation', 'corrected', 'superseded')"
            ),
        ),
        Index(
            "ix_memory_registry_review_due",
            "review_expires_at",
            "id",
            postgresql_where=text("status = 'pending_confirmation'"),
        ),
        Index(
            "ix_memory_registry_purge_due",
            "purge_after",
            "id",
            postgresql_where=text("status = 'delete_pending'"),
        ),
        CheckConstraint("purge_attempts >= 0", name="ck_memory_registry_purge_attempts"),
        Index(
            "ix_memory_registry_native_scope",
            "user_id",
            "memory_level",
            "project_id",
            "agent_id",
            "run_id",
            postgresql_where=text("status = 'active' AND external_memory_id LIKE 'native:%'"),
            sqlite_where=text("status = 'active' AND external_memory_id LIKE 'native:%'"),
        ),
        Index(
            "ix_memory_registry_legacy_visible",
            "id",
            postgresql_where=text(
                "status IN ('active', 'corrected', 'superseded', 'archived') "
                "AND external_memory_id NOT LIKE 'native:%'"
            ),
            sqlite_where=text(
                "status IN ('active', 'corrected', 'superseded', 'archived') "
                "AND external_memory_id NOT LIKE 'native:%'"
            ),
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid4()))
    external_memory_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    provider_instance_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    agent_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    run_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    project_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    memory_level: Mapped[str] = mapped_column(String(32), index=True)
    memory_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    scope: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    consent_status: Mapped[str] = mapped_column(String(32), default="implicit")
    retention_policy: Mapped[str] = mapped_column(String(64), default="default")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    privacy: Mapped[str] = mapped_column(String(32), default="normal", server_default="sensitive")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    supersedes_external_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    importance: Mapped[float] = mapped_column(Float, default=0.5, server_default="0.5")
    entities_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    proposal_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_from_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    provenance_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    conflict_status: Mapped[str] = mapped_column(String(32), default="unreviewed")
    corrected_by_external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purge_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purge_attempts: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False, server_default="0"
    )

    def redact_content_metadata(self) -> None:
        """Remove evidence and derived personal data when content becomes a tombstone."""
        self.proposal_content = None
        self.provenance_json = None
        self.entities_json = "[]"
        self.content_hash = None
        self.occurred_at = None
        self.last_confirmed_at = None


class MemoryProviderPurgeTarget(Base):
    """Remote provider deletion survives a registry or owner hard delete."""

    __tablename__ = "memory_provider_purge_targets"
    __table_args__ = (
        UniqueConstraint(
            "external_memory_id",
            "provider_instance_id",
            name="uq_memory_purge_destination",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_memory_provider_purge_due", "purge_after", "external_memory_id"),
        CheckConstraint("purge_attempts >= 0", name="ck_memory_provider_purge_attempts"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    external_memory_id: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_instance_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    purge_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    purge_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MemoryCandidateKey(Base):
    """Derived lookup keys only; registry remains authoritative for scope/state."""

    __tablename__ = "memory_candidate_keys"
    __table_args__ = (Index("ix_memory_candidate_keys_lookup", "lookup_key", "registry_id"),)

    registry_id: Mapped[str] = mapped_column(
        ForeignKey("memory_registry.id", ondelete="CASCADE"),
        primary_key=True,
    )
    lookup_key: Mapped[str] = mapped_column(String(64), primary_key=True)


class MemoryEntity(Base):
    """Owner- and scope-local canonical entity; person names are not auto-merged."""

    __tablename__ = "memory_entities"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id", "scope_key", "normalized_key", name="uq_memory_entity_key"
        ),
        UniqueConstraint("id", "owner_user_id", name="uq_memory_entity_owner"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid4()))
    owner_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    scope_key: Mapped[str] = mapped_column(String(256), nullable=False)
    normalized_key: Mapped[str] = mapped_column(String(256), nullable=False)
    canonical_label: Mapped[str] = mapped_column(String(256), nullable=False)
    provenance_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class MemoryEntityAlias(Base):
    __tablename__ = "memory_entity_aliases"

    entity_id: Mapped[str] = mapped_column(
        ForeignKey("memory_entities.id", ondelete="CASCADE"), primary_key=True
    )
    normalized_alias: Mapped[str] = mapped_column(String(256), primary_key=True)
    label: Mapped[str] = mapped_column(String(256), nullable=False)
    provenance_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class MemoryEntityLink(Base):
    __tablename__ = "memory_entity_links"
    __table_args__ = (
        ForeignKeyConstraint(
            ["registry_id", "owner_user_id"],
            ["memory_registry.id", "memory_registry.user_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["entity_id", "owner_user_id"],
            ["memory_entities.id", "memory_entities.owner_user_id"],
            ondelete="CASCADE",
        ),
        Index("ix_memory_entity_links_entity", "entity_id", "registry_id"),
    )

    registry_id: Mapped[str] = mapped_column(String, primary_key=True)
    entity_id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    provenance_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class NativeMemoryContent(Base):
    """Canonical native text; the registry owns identity, scope and lifecycle."""

    __tablename__ = "native_memory_content"
    __table_args__ = (
        CheckConstraint("char_length(content) BETWEEN 1 AND 4000", name="ck_native_memory_content"),
        Index("ix_native_memory_content_fts", "search_tsv", postgresql_using="gin"),
    )

    registry_id: Mapped[str] = mapped_column(
        ForeignKey("memory_registry.id", ondelete="CASCADE"), primary_key=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    search_tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple'::regconfig, content)", persisted=True)
    )
    subject: Mapped[str | None] = mapped_column(String(256), nullable=True)
    predicate: Mapped[str | None] = mapped_column(String(256), nullable=True)


class NativeMemoryEmbedding(Base):
    """Immutable embedding per registry version and complete model identity."""

    __tablename__ = "native_memory_embeddings"
    __table_args__ = (
        CheckConstraint("dimensions > 0", name="ck_native_memory_dimensions"),
        CheckConstraint("vector_dims(embedding) = dimensions", name="ck_native_memory_vector_dims"),
        Index("ix_native_memory_embeddings_identity", "embedding_identity", "dimensions"),
    )

    registry_id: Mapped[str] = mapped_column(
        ForeignKey("memory_registry.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    embedding_identity: Mapped[str] = mapped_column(String(160), primary_key=True)
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(), nullable=False, deferred=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class NativeMemoryEntity(Base):
    __tablename__ = "native_memory_entities"
    __table_args__ = (Index("ix_native_memory_entities_lookup", "entity", "registry_id"),)

    registry_id: Mapped[str] = mapped_column(
        ForeignKey("memory_registry.id", ondelete="CASCADE"), primary_key=True
    )
    entity: Mapped[str] = mapped_column(String(256), primary_key=True)


class NativeMemoryImport(Base):
    """Explicit provider mapping and a reversible checkpoint for each imported row."""

    __tablename__ = "native_memory_imports"
    __table_args__ = (
        UniqueConstraint(
            "original_external_id", "original_provider_id", name="uq_native_import_origin"
        ),
    )

    registry_id: Mapped[str] = mapped_column(
        ForeignKey("memory_registry.id", ondelete="CASCADE"), primary_key=True
    )
    original_external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    original_provider_id: Mapped[str] = mapped_column(String(64), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    purge_on_delete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
