"""Make legacy chunk vectors dimension-agnostic.

Revision ID: 0012
Revises: 0011
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    # The fixed-dimension HNSW index cannot serve a variable-dimension column.
    # Model-specific indexes are created on rag_chunk_embeddings per generation.
    op.execute("DROP INDEX IF EXISTS ix_rag_chunks_embedding_hnsw")
    op.execute("ALTER TABLE rag_chunks ALTER COLUMN embedding TYPE vector USING embedding::vector")
    # Move the published local RAG prompt off the heuristic placeholder.
    op.execute(
        "UPDATE ai_prompt_versions "
        "SET provider_key = 'openai_compatible', model_name = 'qwen3.5:4b' "
        "WHERE is_published = true "
        "AND (provider_key = 'local' "
        "OR (provider_key = 'openai_compatible' "
        "AND model_name IN ('local-compatible', 'local-heuristic'))) "
        "AND prompt_template_id IN ("
        "SELECT id FROM ai_prompt_templates WHERE key = 'rag-answer'"
        ")"
    )


def downgrade():
    # Non-1536 vectors cannot be represented by the legacy column, so they are
    # cleared rather than silently truncated. Reindex after downgrading.
    op.execute(
        "ALTER TABLE rag_chunks "
        "ALTER COLUMN embedding TYPE vector(1536) "
        "USING (CASE WHEN embedding IS NULL OR vector_dims(embedding) = 1536 "
        "THEN embedding::vector(1536) ELSE NULL END)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_rag_chunks_embedding_hnsw "
        "ON rag_chunks USING hnsw (embedding vector_cosine_ops)"
    )
