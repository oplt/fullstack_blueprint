"""Add optional native PostgreSQL memory content and embeddings.

Revision ID: 0031
Revises: 0030

The migration is additive. Existing Mem0 records remain untouched and cannot be
served by the native provider without an explicit, validated import.
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import TSVECTOR

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "native_memory_content",
        sa.Column(
            "registry_id",
            sa.String(),
            sa.ForeignKey("memory_registry.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "search_tsv",
            TSVECTOR(),
            sa.Computed("to_tsvector('simple'::regconfig, content)", persisted=True),
        ),
        sa.Column("subject", sa.String(256)),
        sa.Column("predicate", sa.String(256)),
        sa.CheckConstraint(
            "char_length(content) BETWEEN 1 AND 4000", name="ck_native_memory_content"
        ),
    )
    op.create_index(
        "ix_native_memory_content_fts",
        "native_memory_content",
        ["search_tsv"],
        postgresql_using="gin",
    )
    op.create_table(
        "native_memory_embeddings",
        sa.Column(
            "registry_id",
            sa.String(),
            sa.ForeignKey("memory_registry.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("embedding_identity", sa.String(160), primary_key=True),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.CheckConstraint("dimensions > 0", name="ck_native_memory_dimensions"),
        sa.CheckConstraint(
            "vector_dims(embedding) = dimensions", name="ck_native_memory_vector_dims"
        ),
    )
    op.create_index(
        "ix_native_memory_embeddings_identity",
        "native_memory_embeddings",
        ["embedding_identity", "dimensions"],
    )
    op.create_table(
        "native_memory_entities",
        sa.Column(
            "registry_id",
            sa.String(),
            sa.ForeignKey("memory_registry.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("entity", sa.String(256), primary_key=True),
    )
    op.create_index(
        "ix_native_memory_entities_lookup",
        "native_memory_entities",
        ["entity", "registry_id"],
    )
    op.create_table(
        "native_memory_imports",
        sa.Column(
            "registry_id",
            sa.String(),
            sa.ForeignKey("memory_registry.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("original_external_id", sa.String(128), nullable=False, unique=True),
        sa.Column("original_provider_id", sa.String(64), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_memory_registry_native_scope",
        "memory_registry",
        ["user_id", "memory_level", "project_id", "agent_id", "run_id"],
        postgresql_where=sa.text("status = 'active' AND external_memory_id LIKE 'native:%'"),
    )
    op.create_index(
        "ix_memory_registry_legacy_visible",
        "memory_registry",
        ["id"],
        postgresql_where=sa.text(
            "status IN ('active', 'corrected', 'superseded', 'archived') "
            "AND external_memory_id NOT LIKE 'native:%'"
        ),
    )


def downgrade():
    # Refuse destructive rollback while native content remains. Switch providers
    # back and export/verify data before removing these tables explicitly.
    connection = op.get_bind()
    count = connection.execute(
        sa.text(
            "SELECT (SELECT count(*) FROM native_memory_content) + "
            "(SELECT count(*) FROM native_memory_embeddings) + "
            "(SELECT count(*) FROM native_memory_entities) + "
            "(SELECT count(*) FROM native_memory_imports)"
        )
    ).scalar_one()
    if count:
        raise RuntimeError("Native memories must be exported before schema downgrade")
    op.drop_index("ix_memory_registry_legacy_visible", table_name="memory_registry")
    op.drop_index("ix_memory_registry_native_scope", table_name="memory_registry")
    op.drop_table("native_memory_imports")
    op.drop_index("ix_native_memory_entities_lookup", table_name="native_memory_entities")
    op.drop_table("native_memory_entities")
    op.drop_index("ix_native_memory_embeddings_identity", table_name="native_memory_embeddings")
    op.drop_table("native_memory_embeddings")
    op.drop_index("ix_native_memory_content_fts", table_name="native_memory_content")
    op.drop_table("native_memory_content")
