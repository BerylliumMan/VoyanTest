"""082 plan webhooks

Revision ID: 082_plan_webhooks
Revises: 080_ui_elements
"""
from alembic import op

revision = "082_plan_webhooks"
down_revision = "080_ui_elements"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE IF NOT EXISTS webhook_subscriptions (
      id SERIAL PRIMARY KEY,
      project_id INTEGER NOT NULL REFERENCES projects(id),
      plan_id INTEGER REFERENCES test_plans(id) ON DELETE SET NULL,
      name VARCHAR(200) NOT NULL,
      channel VARCHAR(16) NOT NULL DEFAULT 'custom',
      url TEXT NOT NULL,
      secret VARCHAR(200),
      notify_on JSONB,
      at_mobiles JSONB,
      enabled BOOLEAN NOT NULL DEFAULT TRUE,
      last_status VARCHAR(32),
      last_error TEXT,
      last_sent_at TIMESTAMPTZ,
      created_by INTEGER REFERENCES users(id),
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_webhook_subscriptions_project_id ON webhook_subscriptions (project_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS webhook_subscriptions")
