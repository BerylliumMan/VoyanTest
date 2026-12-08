"""080 元素库表

Revision ID: 080_ui_elements
Revises: 076_browser_matrix
"""
from alembic import op
import sqlalchemy as sa

revision = "080_ui_elements"
down_revision = "076_browser_matrix"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 兼容 create_all 已建表：全部幂等
    op.execute("""
        CREATE TABLE IF NOT EXISTS ui_elements (
            id SERIAL PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            parent_id INTEGER REFERENCES ui_elements(id),
            name VARCHAR(200) NOT NULL,
            description TEXT,
            is_folder BOOLEAN NOT NULL DEFAULT FALSE,
            locator_type VARCHAR(32) NOT NULL DEFAULT 'css',
            locator_value TEXT,
            locator_chain JSONB,
            shared BOOLEAN NOT NULL DEFAULT TRUE,
            created_by INTEGER REFERENCES users(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_ui_elements_scope_name UNIQUE (project_id, parent_id, name)
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_ui_elements_project_id ON ui_elements (project_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_ui_elements_project_parent ON ui_elements (project_id, parent_id)")


def downgrade() -> None:
    op.drop_index("ix_ui_elements_project_parent", table_name="ui_elements")
    op.drop_index("ix_ui_elements_project_id", table_name="ui_elements")
    op.drop_table("ui_elements")
