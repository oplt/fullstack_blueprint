"""Remember processed source revisions across cache loss and memory redaction."""

from alembic import op
import sqlalchemy as sa

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "memory_extraction_receipts",
        sa.Column(
            "user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("source_key", sa.String(64), primary_key=True),
    )
    op.execute(
        """
        INSERT INTO memory_extraction_receipts (user_id, source_key)
        SELECT user_id, encode(sha256(convert_to(
            (p->>'source') || ':' || (p->>'source_ref') || ':' || (p->>'source_revision'),
            'UTF8')), 'hex')
        FROM (SELECT user_id, CASE WHEN provenance_json IS JSON OBJECT
              THEN provenance_json::jsonb END AS p FROM memory_registry) AS sources
        WHERE user_id IS NOT NULL AND p->>'source' IS NOT NULL
          AND p->>'source_ref' IS NOT NULL AND p->>'source_revision' IS NOT NULL
        ON CONFLICT DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_table("memory_extraction_receipts")
