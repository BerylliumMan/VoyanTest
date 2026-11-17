"""065: queued_jobs result/created_by.

Revision ID: 065_plan_completion
Revises: 064_ui_from_frontend
"""
from alembic import op

revision = "065_plan_completion"
down_revision = "064_ui_from_frontend"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE queued_jobs ADD COLUMN IF NOT EXISTS result JSONB")
    op.execute("ALTER TABLE queued_jobs ADD COLUMN IF NOT EXISTS created_by INTEGER")
    op.execute("CREATE INDEX IF NOT EXISTS ix_queued_jobs_created_by ON queued_jobs (created_by)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_queued_jobs_created_by")
    op.execute("ALTER TABLE queued_jobs DROP COLUMN IF EXISTS created_by")
    op.execute("ALTER TABLE queued_jobs DROP COLUMN IF EXISTS result")
