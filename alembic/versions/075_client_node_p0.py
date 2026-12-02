"""075 client node P0: storage_state pool + run batch storage_state_id."""
from alembic import op
import sqlalchemy as sa

revision = "075_client_node_p0"
down_revision = "074_agent_node_p1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    from app.database import Base
    import app.models  # noqa: F401  确保模型注册

    Base.metadata.create_all(bind=bind)
    op.execute("ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS storage_state_id INTEGER")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_storage_states_project ON storage_states (project_id)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE run_batches DROP COLUMN IF EXISTS storage_state_id")
    op.execute("DROP TABLE IF EXISTS storage_states")
