"""074：客户端执行节点 P1（批次网络档位）

Revision ID: 074_agent_node_p1
Revises: 069_virtual_services
"""
from alembic import op

revision = "074_agent_node_p1"
down_revision = "069_virtual_services"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS network_profile JSONB"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE run_batches DROP COLUMN IF EXISTS network_profile")
