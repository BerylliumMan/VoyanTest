"""094 批次生命周期：收尾幂等标记

Revision ID: 094_batch_lifecycle
Revises: 092_agent_harness
Create Date: 2026-12-16
"""

from __future__ import annotations

from alembic import op

revision = "094_batch_lifecycle"
down_revision = "092_agent_harness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS finalized_at TIMESTAMPTZ")


def downgrade() -> None:
    op.execute("ALTER TABLE run_batches DROP COLUMN IF EXISTS finalized_at")
