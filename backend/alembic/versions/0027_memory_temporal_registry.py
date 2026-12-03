"""Persist authoritative memory validity, privacy and revision lineage.

Revision ID: 0027
Revises: 0026
"""

import json
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("memory_registry", sa.Column("valid_from", sa.DateTime(timezone=True)))
    op.add_column(
        "memory_registry",
        sa.Column("privacy", sa.String(32), nullable=False, server_default="sensitive"),
    )
    op.add_column(
        "memory_registry", sa.Column("version", sa.Integer(), nullable=False, server_default="1")
    )
    op.add_column("memory_registry", sa.Column("supersedes_external_id", sa.String(128)))

    connection = op.get_bind()
    last_id = ""
    while True:
        rows = connection.execute(
            sa.text(
                "SELECT id, provenance_json FROM memory_registry "
                "WHERE id > :last_id ORDER BY id LIMIT 500"
            ),
            {"last_id": last_id},
        ).fetchall()
        if not rows:
            break
        for row in rows:
            last_id = row.id
            try:
                provenance = json.loads(row.provenance_json or "{}")
            except (TypeError, ValueError):
                provenance = {}
            if not isinstance(provenance, dict):
                provenance = {}
            privacy = provenance.get("privacy")
            if privacy not in {"normal", "sensitive", "do_not_store"}:
                privacy = "sensitive"
            valid_from = provenance.get("valid_from")
            try:
                valid_from = datetime.fromisoformat(valid_from) if valid_from else None
            except (TypeError, ValueError):
                valid_from = None
            if valid_from is not None and valid_from.utcoffset() is None:
                valid_from = None
            provenance["verification"] = "legacy_unverified"
            connection.execute(
                sa.text(
                    "UPDATE memory_registry SET privacy = :privacy, valid_from = :valid_from, "
                    "provenance_json = :provenance_json "
                    "WHERE id = :id"
                ),
                {
                    "id": row.id,
                    "privacy": privacy,
                    "valid_from": valid_from,
                    "provenance_json": json.dumps(provenance, ensure_ascii=True),
                },
            )


def downgrade():
    op.drop_column("memory_registry", "supersedes_external_id")
    op.drop_column("memory_registry", "version")
    op.drop_column("memory_registry", "privacy")
    op.drop_column("memory_registry", "valid_from")
