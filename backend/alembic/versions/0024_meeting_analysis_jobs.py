"""Add asynchronous meeting analysis runs and chunk checkpoints.

Revision ID: 0024
Revises: 0023
"""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("meetings", sa.Column("timezone", sa.String(length=64), nullable=True))
    op.add_column(
        "meeting_participants",
        sa.Column(
            "identity_verified",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "meeting_participants",
        sa.Column("mapping_source", sa.String(length=32), nullable=True),
    )
    op.execute(
        "UPDATE meeting_participants SET identity_verified = true, "
        "mapping_source = 'legacy' WHERE user_id IS NOT NULL"
    )
    op.add_column(
        "meeting_decisions",
        sa.Column("decision_key", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "meeting_decisions",
        sa.Column(
            "transcript_version", sa.Integer(), nullable=False, server_default="0"
        ),
    )
    op.add_column(
        "meeting_decisions",
        sa.Column("superseded_by_id", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "ix_meeting_decisions_decision_key", "meeting_decisions", ["decision_key"]
    )
    op.add_column(
        "meeting_action_proposals",
        sa.Column("action_key", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "meeting_action_proposals",
        sa.Column(
            "parameters_json",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'::json"),
        ),
    )
    op.add_column(
        "meeting_action_proposals",
        sa.Column("parameters_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "meeting_action_proposals",
        sa.Column("approved_by", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "meeting_action_proposals",
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "meeting_action_proposals",
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "meeting_action_proposals",
        sa.Column(
            "resolution_status",
            sa.String(length=32),
            nullable=False,
            server_default="pending",
        ),
    )
    op.alter_column(
        "meeting_participants", "identity_verified", server_default=None
    )
    op.alter_column(
        "meeting_action_proposals", "parameters_json", server_default=None
    )
    op.create_index(
        "ix_meeting_action_proposals_action_key",
        "meeting_action_proposals",
        ["action_key"],
    )

    op.create_table(
        "meeting_analysis_runs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("meeting_id", sa.String(length=64), nullable=False),
        sa.Column("organization_id", sa.String(length=128), nullable=True),
        sa.Column("transcript_id", sa.String(length=64), nullable=False),
        sa.Column("transcript_version", sa.Integer(), nullable=False),
        sa.Column("transcript_digest", sa.String(length=64), nullable=False),
        sa.Column("analysis_key", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("completed_chunks", sa.Integer(), nullable=False),
        sa.Column("total_chunks", sa.Integer(), nullable=False),
        sa.Column("prompt_version", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("processing_policy", sa.String(length=16), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fencing_token", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["meeting_id"], ["meetings.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "meeting_id", "analysis_key", name="uq_meeting_analysis_key"
        ),
    )
    op.create_index(
        "ix_meeting_analysis_runs_meeting_id",
        "meeting_analysis_runs",
        ["meeting_id"],
    )
    op.create_index(
        "ix_meeting_analysis_runs_status",
        "meeting_analysis_runs",
        ["status"],
    )
    op.create_index(
        "ix_meeting_analysis_status_due",
        "meeting_analysis_runs",
        ["status", "lease_expires_at"],
    )

    op.create_table(
        "meeting_analysis_chunks",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("input_digest", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("output_json", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("fencing_token", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"], ["meeting_analysis_runs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "run_id", "chunk_index", name="uq_meeting_analysis_chunk_index"
        ),
    )
    op.create_index(
        "ix_meeting_analysis_chunks_run_id",
        "meeting_analysis_chunks",
        ["run_id"],
    )
    op.create_index(
        "ix_meeting_analysis_chunks_status",
        "meeting_analysis_chunks",
        ["status"],
    )


def downgrade():
    op.drop_index(
        "ix_meeting_analysis_chunks_status", table_name="meeting_analysis_chunks"
    )
    op.drop_index(
        "ix_meeting_analysis_chunks_run_id", table_name="meeting_analysis_chunks"
    )
    op.drop_table("meeting_analysis_chunks")
    op.drop_index(
        "ix_meeting_analysis_status_due", table_name="meeting_analysis_runs"
    )
    op.drop_index(
        "ix_meeting_analysis_runs_status", table_name="meeting_analysis_runs"
    )
    op.drop_index(
        "ix_meeting_analysis_runs_meeting_id", table_name="meeting_analysis_runs"
    )
    op.drop_table("meeting_analysis_runs")
    op.drop_index(
        "ix_meeting_action_proposals_action_key",
        table_name="meeting_action_proposals",
    )
    op.drop_column("meeting_action_proposals", "resolution_status")
    op.drop_column("meeting_action_proposals", "revision")
    op.drop_column("meeting_action_proposals", "approved_at")
    op.drop_column("meeting_action_proposals", "approved_by")
    op.drop_column("meeting_action_proposals", "parameters_hash")
    op.drop_column("meeting_action_proposals", "parameters_json")
    op.drop_column("meeting_action_proposals", "action_key")
    op.drop_index(
        "ix_meeting_decisions_decision_key", table_name="meeting_decisions"
    )
    op.drop_column("meeting_decisions", "superseded_by_id")
    op.drop_column("meeting_decisions", "transcript_version")
    op.drop_column("meeting_decisions", "decision_key")
    op.drop_column("meeting_participants", "mapping_source")
    op.drop_column("meeting_participants", "identity_verified")
    op.drop_column("meetings", "timezone")
