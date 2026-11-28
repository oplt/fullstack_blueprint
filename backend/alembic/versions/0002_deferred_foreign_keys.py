"""add deferred foreign keys omitted by the initial schema

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-28 19:45:00.000000

The squashed initial schema declared two ``use_alter`` foreign keys inside
``create_table``. Alembic does not emit deferred constraints from
``op.create_table``, so fresh databases were missing them and ``alembic check``
reported schema drift. This revision adds them idempotently.
"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: Union[str, Sequence[str], None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint WHERE conname = 'fk_template_active_version'
            ) THEN
                ALTER TABLE ai_prompt_templates
                    ADD CONSTRAINT fk_template_active_version
                    FOREIGN KEY (active_version_id)
                    REFERENCES ai_prompt_versions (id)
                    ON DELETE SET NULL;
            END IF;
        END
        $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'fk_rag_documents_current_revision'
            ) THEN
                ALTER TABLE rag_documents
                    ADD CONSTRAINT fk_rag_documents_current_revision
                    FOREIGN KEY (current_revision_id)
                    REFERENCES rag_document_revisions (id)
                    ON DELETE SET NULL;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(
        "ALTER TABLE ai_prompt_templates DROP CONSTRAINT IF EXISTS fk_template_active_version"
    )
    op.execute(
        "ALTER TABLE rag_documents DROP CONSTRAINT IF EXISTS fk_rag_documents_current_revision"
    )
