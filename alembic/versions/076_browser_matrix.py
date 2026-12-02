"""076 browser matrix + device emulation."""
from alembic import op

revision = "076_browser_matrix"
down_revision = "075_client_node_p0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS browser VARCHAR(16)")
    op.execute("ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS device_profile JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE run_batches DROP COLUMN IF EXISTS device_profile")
    op.execute("ALTER TABLE run_batches DROP COLUMN IF EXISTS browser")
