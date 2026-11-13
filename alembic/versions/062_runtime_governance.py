"""062: worker heartbeat, cross-worker controls, job queue, project batch quota."""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "062_runtime_governance"
down_revision: Union[str, Sequence[str], None] = "059_project_concurrency"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS owner_worker_id VARCHAR(128)")
    op.execute("ALTER TABLE test_runs ADD COLUMN IF NOT EXISTS owner_worker_id VARCHAR(128)")
    op.execute("ALTER TABLE projects ADD COLUMN IF NOT EXISTS max_active_batches INTEGER")
    op.execute("CREATE INDEX IF NOT EXISTS ix_run_batches_owner_worker_id ON run_batches (owner_worker_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_test_runs_owner_worker_id ON test_runs (owner_worker_id)")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS worker_heartbeats (
            id SERIAL PRIMARY KEY,
            worker_id VARCHAR(128) NOT NULL UNIQUE,
            hostname VARCHAR(128) NOT NULL,
            pid INTEGER NOT NULL,
            status VARCHAR(16) NOT NULL DEFAULT 'live',
            started_at TIMESTAMPTZ DEFAULT now(),
            heartbeat_at TIMESTAMPTZ DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_worker_heartbeats_heartbeat_at ON worker_heartbeats (heartbeat_at)")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS batch_controls (
            id SERIAL PRIMARY KEY,
            batch_id INTEGER NOT NULL UNIQUE,
            stop_requested INTEGER NOT NULL DEFAULT 0,
            updated_at TIMESTAMPTZ DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_batch_controls_batch_id ON batch_controls (batch_id)")
    op.execute("ALTER TABLE batch_controls ADD COLUMN IF NOT EXISTS pause_requested INTEGER NOT NULL DEFAULT 0")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS queued_jobs (
            id SERIAL PRIMARY KEY,
            kind VARCHAR(32) NOT NULL,
            payload JSONB NOT NULL DEFAULT '{}'::jsonb,
            status VARCHAR(16) NOT NULL DEFAULT 'queued',
            priority INTEGER NOT NULL DEFAULT 0,
            owner_worker_id VARCHAR(128),
            attempts INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            scheduled_at TIMESTAMPTZ DEFAULT now(),
            started_at TIMESTAMPTZ,
            finished_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_queued_jobs_kind ON queued_jobs (kind)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_queued_jobs_status ON queued_jobs (status)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_queued_jobs_owner_worker_id ON queued_jobs (owner_worker_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS queued_jobs")
    op.execute("DROP TABLE IF EXISTS batch_controls")
    op.execute("DROP TABLE IF EXISTS worker_heartbeats")
    op.execute("ALTER TABLE projects DROP COLUMN IF EXISTS max_active_batches")
    op.execute("ALTER TABLE test_runs DROP COLUMN IF EXISTS owner_worker_id")
    op.execute("ALTER TABLE run_batches DROP COLUMN IF EXISTS owner_worker_id")
