"""Add owner-scoped entity catalog, aliases and many-to-many links.

Revision ID: 0033
Revises: 0032
"""

import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint("uq_memory_registry_owner", "memory_registry", ["id", "user_id"])
    op.create_table(
        "memory_entities",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "owner_user_id",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("scope_key", sa.String(256), nullable=False),
        sa.Column("normalized_key", sa.String(256), nullable=False),
        sa.Column("canonical_label", sa.String(256), nullable=False),
        sa.Column("provenance_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "owner_user_id", "scope_key", "normalized_key", name="uq_memory_entity_key"
        ),
        sa.UniqueConstraint("id", "owner_user_id", name="uq_memory_entity_owner"),
    )
    op.create_index("ix_memory_entities_owner_user_id", "memory_entities", ["owner_user_id"])
    op.create_table(
        "memory_entity_aliases",
        sa.Column(
            "entity_id",
            sa.String(),
            sa.ForeignKey("memory_entities.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("normalized_alias", sa.String(256), primary_key=True),
        sa.Column("label", sa.String(256), nullable=False),
        sa.Column("provenance_json", sa.Text(), nullable=False),
    )
    op.create_table(
        "memory_entity_links",
        sa.Column("registry_id", sa.String(), primary_key=True),
        sa.Column("entity_id", sa.String(), primary_key=True),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("provenance_json", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["registry_id", "owner_user_id"],
            ["memory_registry.id", "memory_registry.user_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["entity_id", "owner_user_id"],
            ["memory_entities.id", "memory_entities.owner_user_id"],
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_memory_entity_links_entity", "memory_entity_links", ["entity_id", "registry_id"]
    )


def downgrade():
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM memory_entity_links LIMIT 1")).first():
        raise RuntimeError("Export memory entity links before downgrade")
    op.drop_index("ix_memory_entity_links_entity", table_name="memory_entity_links")
    op.drop_table("memory_entity_links")
    op.drop_table("memory_entity_aliases")
    op.drop_index("ix_memory_entities_owner_user_id", table_name="memory_entities")
    op.drop_table("memory_entities")
    op.drop_constraint("uq_memory_registry_owner", "memory_registry", type_="unique")
