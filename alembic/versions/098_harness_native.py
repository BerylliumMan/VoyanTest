"""098 Harness 全域化：会话域/上下文、AI 洞察缓存、变更记录、批次分享

Revision ID: 098_harness_native
Revises: 094_batch_lifecycle
Create Date: 2026-12-24
"""

from __future__ import annotations

from alembic import op

revision = "098_harness_native"
down_revision = "094_batch_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE harness_sessions ADD COLUMN IF NOT EXISTS surface VARCHAR(16) NOT NULL DEFAULT 'tasks'")
    op.execute("ALTER TABLE harness_sessions ADD COLUMN IF NOT EXISTS context JSONB")
    op.execute("ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS share_token VARCHAR(64)")
    op.execute("ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS share_created_at TIMESTAMPTZ")
    op.execute(
        "CREATE TABLE IF NOT EXISTS harness_insights ("
        "id BIGSERIAL PRIMARY KEY, project_id INTEGER NOT NULL DEFAULT 0, "
        "surface VARCHAR(16) NOT NULL DEFAULT 'tasks', entity_id VARCHAR(64) NOT NULL DEFAULT '', "
        "kind VARCHAR(32) NOT NULL DEFAULT 'digest', content JSONB NOT NULL DEFAULT '{}'::jsonb, "
        "source VARCHAR(16) NOT NULL DEFAULT 'rule', model VARCHAR(128), "
        "generated_at TIMESTAMPTZ NOT NULL DEFAULT now(), expires_at TIMESTAMPTZ, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_harness_insights_scope UNIQUE (project_id, surface, entity_id, kind))"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS harness_changes ("
        "id BIGSERIAL PRIMARY KEY, project_id INTEGER, "
        "entity_type VARCHAR(32) NOT NULL DEFAULT '', entity_id VARCHAR(64) NOT NULL DEFAULT '', "
        "action VARCHAR(32) NOT NULL DEFAULT 'update', session_id VARCHAR(32), "
        "summary TEXT NOT NULL DEFAULT '', before JSONB, after JSONB, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
    )
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_run_batches_share_token ON run_batches (share_token)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_harness_insights_project_surface ON harness_insights (project_id, surface, created_at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_harness_changes_entity ON harness_changes (entity_type, entity_id, created_at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_harness_changes_project ON harness_changes (project_id, created_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS harness_changes")
    op.execute("DROP TABLE IF EXISTS harness_insights")
    op.execute("DROP INDEX IF EXISTS ix_run_batches_share_token")
    op.execute("ALTER TABLE run_batches DROP COLUMN IF EXISTS share_created_at")
    op.execute("ALTER TABLE run_batches DROP COLUMN IF EXISTS share_token")
    op.execute("ALTER TABLE harness_sessions DROP COLUMN IF EXISTS context")
    op.execute("ALTER TABLE harness_sessions DROP COLUMN IF EXISTS surface")
