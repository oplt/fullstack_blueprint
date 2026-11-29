"""Add tenant-safe associations, analysis versions and nullable agent runs.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-29
"""

from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column(
        "ai_workflow_runs",
        "agent_definition_id",
        existing_type=sa.String(),
        nullable=True,
    )
    op.add_column(
        "meetings",
        sa.Column("analysis_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "meeting_decisions",
        sa.Column("analysis_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "meeting_action_proposals",
        sa.Column("analysis_version", sa.Integer(), nullable=False, server_default="0"),
    )

    op.create_foreign_key(
        "fk_speech_recordings_project",
        "speech_recordings",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_speech_recordings_conversation",
        "speech_recordings",
        "ai_conversations",
        ["conversation_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_voice_notes_recording",
        "voice_notes",
        "speech_recordings",
        ["recording_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_voice_notes_transcript",
        "voice_notes",
        "speech_transcripts",
        ["transcript_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_voice_notes_project",
        "voice_notes",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_voice_notes_conversation",
        "voice_notes",
        "ai_conversations",
        ["conversation_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_meetings_recording",
        "meetings",
        "speech_recordings",
        ["recording_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_meetings_project",
        "meetings",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_meeting_participants_user",
        "meeting_participants",
        "users",
        ["user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_meeting_actions_assignee",
        "meeting_action_proposals",
        "users",
        ["assignee_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade():
    op.drop_constraint(
        "fk_meeting_actions_assignee", "meeting_action_proposals", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_meeting_participants_user", "meeting_participants", type_="foreignkey"
    )
    op.drop_constraint("fk_meetings_project", "meetings", type_="foreignkey")
    op.drop_constraint("fk_meetings_recording", "meetings", type_="foreignkey")
    op.drop_constraint("fk_voice_notes_conversation", "voice_notes", type_="foreignkey")
    op.drop_constraint("fk_voice_notes_project", "voice_notes", type_="foreignkey")
    op.drop_constraint("fk_voice_notes_transcript", "voice_notes", type_="foreignkey")
    op.drop_constraint("fk_voice_notes_recording", "voice_notes", type_="foreignkey")
    op.drop_constraint(
        "fk_speech_recordings_conversation", "speech_recordings", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_speech_recordings_project", "speech_recordings", type_="foreignkey"
    )
    op.drop_column("meeting_action_proposals", "analysis_version")
    op.drop_column("meeting_decisions", "analysis_version")
    op.drop_column("meetings", "analysis_version")
    op.alter_column(
        "ai_workflow_runs",
        "agent_definition_id",
        existing_type=sa.String(),
        nullable=False,
    )
