"""092 agent harness tables

Revision ID: 092_agent_harness
Revises: 082_plan_webhooks
Create Date: 2026-12-14
"""

from __future__ import annotations

from alembic import op

revision = "092_agent_harness"
down_revision = "082_plan_webhooks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS harness_profiles (
            id SERIAL PRIMARY KEY,
            name VARCHAR(64) NOT NULL UNIQUE,
            display_name VARCHAR(128) NOT NULL DEFAULT '',
            description TEXT,
            system_prompt TEXT NOT NULL DEFAULT '',
            tool_allowlist JSONB NOT NULL DEFAULT '[]'::jsonb,
            approval_tools JSONB NOT NULL DEFAULT '[]'::jsonb,
            max_turns INTEGER NOT NULL DEFAULT 20,
            max_tool_calls INTEGER NOT NULL DEFAULT 60,
            timeout_s INTEGER NOT NULL DEFAULT 900,
            is_builtin BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS harness_sessions (
            id VARCHAR(32) PRIMARY KEY,
            project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
            profile_id INTEGER REFERENCES harness_profiles(id) ON DELETE SET NULL,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            title VARCHAR(200) NOT NULL DEFAULT '',
            goal TEXT NOT NULL DEFAULT '',
            status VARCHAR(24) NOT NULL DEFAULT 'queued',
            owner_worker_id VARCHAR(128),
            model VARCHAR(128),
            turns_used INTEGER NOT NULL DEFAULT 0,
            tool_calls_used INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            started_at TIMESTAMPTZ,
            finished_at TIMESTAMPTZ,
            heartbeat_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS harness_messages (
            id BIGSERIAL PRIMARY KEY,
            session_id VARCHAR(32) NOT NULL REFERENCES harness_sessions(id) ON DELETE CASCADE,
            role VARCHAR(16) NOT NULL DEFAULT 'user',
            content TEXT NOT NULL DEFAULT '',
            consumed_seq INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS harness_events (
            id BIGSERIAL PRIMARY KEY,
            session_id VARCHAR(32) NOT NULL REFERENCES harness_sessions(id) ON DELETE CASCADE,
            seq INTEGER NOT NULL,
            type VARCHAR(32) NOT NULL,
            payload JSONB NOT NULL DEFAULT '{}'::jsonb,
            summary TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_harness_events_session_seq UNIQUE (session_id, seq)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS harness_approvals (
            id SERIAL PRIMARY KEY,
            session_id VARCHAR(32) NOT NULL REFERENCES harness_sessions(id) ON DELETE CASCADE,
            event_seq INTEGER NOT NULL DEFAULT 0,
            tool_name VARCHAR(64) NOT NULL,
            arguments JSONB NOT NULL DEFAULT '{}'::jsonb,
            status VARCHAR(16) NOT NULL DEFAULT 'pending',
            decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            comment TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            decided_at TIMESTAMPTZ
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS harness_artifacts (
            id BIGSERIAL PRIMARY KEY,
            session_id VARCHAR(32) NOT NULL REFERENCES harness_sessions(id) ON DELETE CASCADE,
            kind VARCHAR(24) NOT NULL DEFAULT 'file',
            name VARCHAR(255) NOT NULL DEFAULT '',
            path TEXT,
            meta JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    for sql in (
        "CREATE INDEX IF NOT EXISTS ix_harness_sessions_project_status ON harness_sessions (project_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_harness_sessions_owner_heartbeat ON harness_sessions (owner_worker_id, heartbeat_at)",
        "CREATE INDEX IF NOT EXISTS ix_harness_messages_session ON harness_messages (session_id, id)",
        "CREATE INDEX IF NOT EXISTS ix_harness_events_session_seq ON harness_events (session_id, seq)",
        "CREATE INDEX IF NOT EXISTS ix_harness_approvals_session_status ON harness_approvals (session_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_harness_approvals_status ON harness_approvals (status)",
        "CREATE INDEX IF NOT EXISTS ix_harness_artifacts_session ON harness_artifacts (session_id)",
    ):
        op.execute(sql)


def downgrade() -> None:
    for table in ("harness_artifacts", "harness_approvals", "harness_events", "harness_messages", "harness_sessions", "harness_profiles"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
