"""Add project task and membership query indexes."""

from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_project_tasks_project_status_position",
        "project_tasks",
        ["project_id", "status", "position"],
    )
    op.create_index(
        "ix_project_tasks_project_due_date",
        "project_tasks",
        ["project_id", "due_date"],
    )
    op.create_index(
        "ix_project_members_user_project",
        "project_members",
        ["user_id", "project_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_project_members_user_project", table_name="project_members")
    op.drop_index("ix_project_tasks_project_due_date", table_name="project_tasks")
    op.drop_index("ix_project_tasks_project_status_position", table_name="project_tasks")
