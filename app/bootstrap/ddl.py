"""启动期字段迁移（DDL）——094 从 app.main 抽取。

约定：所有语句幂等（IF NOT EXISTS / ADD COLUMN IF NOT EXISTS）；每条语句带
lock_timeout/statement_timeout，拿不到锁只告警跳过并继续，保证 API 能先起来。
"""

from __future__ import annotations

import logging

from sqlalchemy import text

logger = logging.getLogger(__name__)


async def apply_startup_ddl(engine) -> None:
    """在引擎就绪后执行全部幂等 DDL 与列补齐。"""
    import app.database as db_mod

    AsyncSessionLocal = db_mod.AsyncSessionLocal
    # 088：启动 DDL 不能让执行中的批次/长事务无限阻塞服务启动。
    # 每个语句设置 lock_timeout/statement_timeout；拿不到锁就跳过并告警，
    # 保证 API 能先起来（字段已由 alembic 迁移补齐时完全无影响）。
    _STARTUP_DDL_LOCK_TIMEOUT_MS = 3000
    _STARTUP_DDL_STATEMENT_TIMEOUT_MS = 15000

    async def _ddl(sql: str, label: str) -> None:
        """Run one DDL statement with AUTOCOMMIT and bounded lock wait."""
        try:
            async with engine.connect() as conn:
                await conn.execution_options(isolation_level="AUTOCOMMIT")
                try:
                    await conn.execute(text(
                        f"SET lock_timeout = '{_STARTUP_DDL_LOCK_TIMEOUT_MS}ms'"
                    ))
                    await conn.execute(text(
                        f"SET statement_timeout = '{_STARTUP_DDL_STATEMENT_TIMEOUT_MS}ms'"
                    ))
                except Exception:  # noqa: BLE001 - 非 PostgreSQL（如 sqlite）忽略
                    pass
                await conn.execute(text(sql))
        except Exception as exc:
            message = str(exc).lower()
            if "lock timeout" in message or "statement timeout" in message:
                logger.warning(
                    "%s 因数据库锁等待超时被跳过（可能有执行中的批次/事务）；"
                    "字段通常已由 alembic 迁移补齐，稍后可执行 alembic upgrade head 校验: %s",
                    label, sql,
                )
            else:
                logger.warning("%s 失败（非关键，继续）: %s", label, sql, exc_info=True)

    await _ddl(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS nickname VARCHAR(255)",
        "users.nickname 迁移",
    )
    await _ddl(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS email VARCHAR(255)",
        "users.email 迁移",
    )
    await _ddl(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS triggered_by VARCHAR(255)",
        "run_batches.triggered_by 迁移",
    )
    for _col_sql in (
        "ALTER TABLE test_runs ADD COLUMN IF NOT EXISTS failure_kind VARCHAR(16)",
        "ALTER TABLE test_runs ADD COLUMN IF NOT EXISTS failure_reason TEXT",
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS auto_retry BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS failure_summary JSON",
        "CREATE INDEX IF NOT EXISTS ix_test_runs_batch_kind ON test_runs (batch_id, failure_kind)",
        # 049：同一批次最多一个自动重试子批次（并发收尾的幂等兜底）。
        # 部分索引只在 auto_retry 为真时生效，手动重跑不受约束。
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_run_batches_auto_retry_parent "
        "ON run_batches (parent_batch_id) WHERE auto_retry",
    ):
        await _ddl(_col_sql, "049 失败分类字段迁移")
    for _col_sql in (
        "CREATE INDEX IF NOT EXISTS ix_test_plans_project ON test_plans (project_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_test_plan_items_plan_status ON test_plan_items (plan_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_test_plan_items_assignee ON test_plan_items (assignee_id, due_date)",
        "CREATE INDEX IF NOT EXISTS ix_test_cycles_plan ON test_cycles (plan_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_test_cycle_items_cycle ON test_cycle_items (cycle_id, sort_order)",
        "CREATE INDEX IF NOT EXISTS ix_comments_entity ON comments (entity_type, entity_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_case_reviews_reviewer_status ON case_reviews (reviewer_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_case_reviews_case_status ON case_reviews (case_id, status)",
        # changes_requested 长度 17：SQLite 不校验，PostgreSQL 必须放宽。
        "ALTER TABLE case_reviews ALTER COLUMN status TYPE VARCHAR(32)",
    ):
        await _ddl(_col_sql, "050 测试管理索引")
    for _col_sql in (
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS parallelism INTEGER",
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS shard_count INTEGER",
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS shard_plan JSON",
        "ALTER TABLE test_runs ADD COLUMN IF NOT EXISTS worker_label VARCHAR(64)",
        "ALTER TABLE test_runs ADD COLUMN IF NOT EXISTS shard_index INTEGER",
    ):
        await _ddl(_col_sql, "051 并行执行字段迁移")
    await _ddl(
        "ALTER TABLE test_runs ADD COLUMN IF NOT EXISTS visual_diff JSONB",
        "054 视觉差异字段迁移",
    )
    await _ddl(
        "ALTER TABLE projects ADD COLUMN IF NOT EXISTS visual_diff_threshold DOUBLE PRECISION",
        "057 项目视觉阈值迁移",
    )
    await _ddl(
        "ALTER TABLE projects ADD COLUMN IF NOT EXISTS max_concurrency INTEGER",
        "059 项目并发上限迁移",
    )
    await _ddl(
        "ALTER TABLE projects ADD COLUMN IF NOT EXISTS max_active_batches INTEGER",
        "062 项目批次上限迁移",
    )
    await _ddl(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS owner_worker_id VARCHAR(128)",
        "062 批次 worker 归属迁移",
    )
    await _ddl(
        "ALTER TABLE test_runs ADD COLUMN IF NOT EXISTS owner_worker_id VARCHAR(128)",
        "062 运行 worker 归属迁移",
    )
    await _ddl(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS network_profile JSONB",
        "074 批次网络档位迁移",
    )
    await _ddl(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS storage_state_id INTEGER",
        "075 批次登录态迁移",
    )
    await _ddl(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS browser VARCHAR(16)",
        "076 批次浏览器迁移",
    )
    await _ddl(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS device_profile JSONB",
        "076 批次设备仿真迁移",
    )
    # 094：批次收尾幂等标记
    await _ddl(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS finalized_at TIMESTAMPTZ",
        "094 批次收尾幂等标记迁移",
    )
    await _ddl(
        "ALTER TABLE batch_controls ADD COLUMN IF NOT EXISTS pause_requested INTEGER NOT NULL DEFAULT 0",
        "062 批次暂停标记迁移",
    )
    await _ddl(
        "ALTER TABLE queued_jobs ADD COLUMN IF NOT EXISTS result JSONB",
        "065 队列任务结果迁移",
    )
    await _ddl(
        "ALTER TABLE queued_jobs ADD COLUMN IF NOT EXISTS created_by INTEGER",
        "065 队列任务创建人迁移",
    )
    await _ddl(
        "CREATE TABLE IF NOT EXISTS webhook_subscriptions ("
        "id SERIAL PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), "
        "plan_id INTEGER REFERENCES test_plans(id) ON DELETE SET NULL, "
        "name VARCHAR(200) NOT NULL, channel VARCHAR(16) NOT NULL DEFAULT 'custom', "
        "url TEXT NOT NULL, secret VARCHAR(200), notify_on JSONB, at_mobiles JSONB, "
        "enabled BOOLEAN NOT NULL DEFAULT TRUE, last_status VARCHAR(32), last_error TEXT, "
        "last_sent_at TIMESTAMPTZ, created_by INTEGER REFERENCES users(id), "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now())",
        "082 Webhook 订阅表",
    )
    await _ddl(
        "CREATE INDEX IF NOT EXISTS ix_webhook_subscriptions_project_id ON webhook_subscriptions (project_id)",
        "082 Webhook 项目索引",
    )
    # ── 092 Agent Harness ──
    await _ddl(
        "CREATE TABLE IF NOT EXISTS harness_profiles ("
        "id SERIAL PRIMARY KEY, name VARCHAR(64) NOT NULL UNIQUE, "
        "display_name VARCHAR(128) NOT NULL DEFAULT '', description TEXT, "
        "system_prompt TEXT NOT NULL DEFAULT '', tool_allowlist JSONB NOT NULL DEFAULT '[]'::jsonb, "
        "approval_tools JSONB NOT NULL DEFAULT '[]'::jsonb, "
        "max_turns INTEGER NOT NULL DEFAULT 20, max_tool_calls INTEGER NOT NULL DEFAULT 60, "
        "timeout_s INTEGER NOT NULL DEFAULT 900, is_builtin BOOLEAN NOT NULL DEFAULT FALSE, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now())",
        "092 Agent Profile 表",
    )
    await _ddl(
        "CREATE TABLE IF NOT EXISTS harness_sessions ("
        "id VARCHAR(32) PRIMARY KEY, "
        "project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL, "
        "profile_id INTEGER REFERENCES harness_profiles(id) ON DELETE SET NULL, "
        "created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, "
        "title VARCHAR(200) NOT NULL DEFAULT '', goal TEXT NOT NULL DEFAULT '', "
        "status VARCHAR(24) NOT NULL DEFAULT 'queued', owner_worker_id VARCHAR(128), "
        "model VARCHAR(128), turns_used INTEGER NOT NULL DEFAULT 0, "
        "tool_calls_used INTEGER NOT NULL DEFAULT 0, last_error TEXT, "
        "started_at TIMESTAMPTZ, finished_at TIMESTAMPTZ, heartbeat_at TIMESTAMPTZ, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now())",
        "092 Agent Session 表",
    )
    await _ddl(
        "CREATE TABLE IF NOT EXISTS harness_messages ("
        "id BIGSERIAL PRIMARY KEY, session_id VARCHAR(32) NOT NULL REFERENCES harness_sessions(id) ON DELETE CASCADE, "
        "role VARCHAR(16) NOT NULL DEFAULT 'user', content TEXT NOT NULL DEFAULT '', "
        "consumed_seq INTEGER NOT NULL DEFAULT 0, created_at TIMESTAMPTZ NOT NULL DEFAULT now())",
        "092 Agent Message 表",
    )
    await _ddl(
        "CREATE TABLE IF NOT EXISTS harness_events ("
        "id BIGSERIAL PRIMARY KEY, session_id VARCHAR(32) NOT NULL REFERENCES harness_sessions(id) ON DELETE CASCADE, "
        "seq INTEGER NOT NULL, type VARCHAR(32) NOT NULL, payload JSONB NOT NULL DEFAULT '{}'::jsonb, "
        "summary TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_harness_events_session_seq UNIQUE (session_id, seq))",
        "092 Agent Event 表",
    )
    await _ddl(
        "CREATE TABLE IF NOT EXISTS harness_approvals ("
        "id SERIAL PRIMARY KEY, session_id VARCHAR(32) NOT NULL REFERENCES harness_sessions(id) ON DELETE CASCADE, "
        "event_seq INTEGER NOT NULL DEFAULT 0, tool_name VARCHAR(64) NOT NULL, "
        "arguments JSONB NOT NULL DEFAULT '{}'::jsonb, status VARCHAR(16) NOT NULL DEFAULT 'pending', "
        "decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL, comment TEXT, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), decided_at TIMESTAMPTZ)",
        "092 Agent Approval 表",
    )
    await _ddl(
        "CREATE TABLE IF NOT EXISTS harness_artifacts ("
        "id BIGSERIAL PRIMARY KEY, session_id VARCHAR(32) NOT NULL REFERENCES harness_sessions(id) ON DELETE CASCADE, "
        "kind VARCHAR(24) NOT NULL DEFAULT 'file', name VARCHAR(255) NOT NULL DEFAULT '', "
        "path TEXT, meta JSONB NOT NULL DEFAULT '{}'::jsonb, created_at TIMESTAMPTZ NOT NULL DEFAULT now())",
        "092 Agent Artifact 表",
    )
    for _idx_sql in (
        "CREATE INDEX IF NOT EXISTS ix_harness_sessions_project_status ON harness_sessions (project_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_harness_sessions_owner_heartbeat ON harness_sessions (owner_worker_id, heartbeat_at)",
        "CREATE INDEX IF NOT EXISTS ix_harness_messages_session ON harness_messages (session_id, id)",
        "CREATE INDEX IF NOT EXISTS ix_harness_events_session_seq ON harness_events (session_id, seq)",
        "CREATE INDEX IF NOT EXISTS ix_harness_approvals_session_status ON harness_approvals (session_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_harness_approvals_status ON harness_approvals (status)",
        "CREATE INDEX IF NOT EXISTS ix_harness_artifacts_session ON harness_artifacts (session_id)",
    ):
        await _ddl(_idx_sql, "092 Agent Harness 索引")
    # ── 097 Harness P1：协作团队 / 知识库 / 固化 / 分享 ──
    for _col_sql in (
        "ALTER TABLE harness_sessions ADD COLUMN IF NOT EXISTS team_id VARCHAR(32)",
        "ALTER TABLE harness_sessions ADD COLUMN IF NOT EXISTS solidified_case_id INTEGER",
        "ALTER TABLE harness_sessions ADD COLUMN IF NOT EXISTS share_token VARCHAR(64)",
        "ALTER TABLE harness_sessions ADD COLUMN IF NOT EXISTS share_created_at TIMESTAMPTZ",
    ):
        await _ddl(_col_sql, "097 Harness 会话字段迁移")
    await _ddl(
        "CREATE TABLE IF NOT EXISTS harness_teams ("
        "id VARCHAR(32) PRIMARY KEY, "
        "project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL, "
        "created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, "
        "title VARCHAR(200) NOT NULL DEFAULT '', goal TEXT NOT NULL DEFAULT '', "
        "status VARCHAR(24) NOT NULL DEFAULT 'queued', max_parallel INTEGER NOT NULL DEFAULT 2, "
        "worker_profile_id INTEGER REFERENCES harness_profiles(id) ON DELETE SET NULL, "
        "reviewer_profile_id INTEGER REFERENCES harness_profiles(id) ON DELETE SET NULL, "
        "reviewer_verdict VARCHAR(32), summary TEXT, report_path TEXT, error TEXT, "
        "share_token VARCHAR(64), share_created_at TIMESTAMPTZ, "
        "started_at TIMESTAMPTZ, finished_at TIMESTAMPTZ, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now())",
        "097 协作团队表",
    )
    for _col_sql in (
        "ALTER TABLE harness_teams ADD COLUMN IF NOT EXISTS share_token VARCHAR(64)",
        "ALTER TABLE harness_teams ADD COLUMN IF NOT EXISTS share_created_at TIMESTAMPTZ",
    ):
        await _ddl(_col_sql, "097 协作团队分享字段迁移")
    await _ddl(
        "CREATE TABLE IF NOT EXISTS harness_team_tasks ("
        "id BIGSERIAL PRIMARY KEY, "
        "team_id VARCHAR(32) NOT NULL REFERENCES harness_teams(id) ON DELETE CASCADE, "
        "seq INTEGER NOT NULL, title VARCHAR(200) NOT NULL DEFAULT '', goal TEXT NOT NULL DEFAULT '', "
        "profile_id INTEGER REFERENCES harness_profiles(id) ON DELETE SET NULL, "
        "status VARCHAR(16) NOT NULL DEFAULT 'queued', session_id VARCHAR(32), "
        "result_summary TEXT, error TEXT, started_at TIMESTAMPTZ, finished_at TIMESTAMPTZ, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_harness_team_tasks_team_seq UNIQUE (team_id, seq))",
        "097 协作子任务表",
    )
    await _ddl(
        "CREATE TABLE IF NOT EXISTS harness_team_events ("
        "id BIGSERIAL PRIMARY KEY, "
        "team_id VARCHAR(32) NOT NULL REFERENCES harness_teams(id) ON DELETE CASCADE, "
        "seq INTEGER NOT NULL, type VARCHAR(32) NOT NULL, payload JSONB NOT NULL DEFAULT '{}'::jsonb, "
        "summary TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_harness_team_events_team_seq UNIQUE (team_id, seq))",
        "097 协作事件表",
    )
    await _ddl(
        "CREATE TABLE IF NOT EXISTS harness_knowledge ("
        "id BIGSERIAL PRIMARY KEY, "
        "project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE, "
        "title VARCHAR(200) NOT NULL DEFAULT '', content TEXT NOT NULL DEFAULT '', "
        "tags VARCHAR(200) NOT NULL DEFAULT '', source_session_id VARCHAR(32), "
        "source_team_id VARCHAR(32), created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, "
        "enabled BOOLEAN NOT NULL DEFAULT TRUE, use_count INTEGER NOT NULL DEFAULT 0, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now())",
        "097 知识库表",
    )
    for _idx_sql in (
        "CREATE INDEX IF NOT EXISTS ix_harness_sessions_team ON harness_sessions (team_id)",
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_harness_sessions_share_token ON harness_sessions (share_token)",
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_harness_teams_share_token ON harness_teams (share_token)",
        "CREATE INDEX IF NOT EXISTS ix_harness_teams_project_status ON harness_teams (project_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_harness_teams_created ON harness_teams (created_by, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_harness_team_tasks_team ON harness_team_tasks (team_id, seq)",
        "CREATE INDEX IF NOT EXISTS ix_harness_team_tasks_status ON harness_team_tasks (status)",
        "CREATE INDEX IF NOT EXISTS ix_harness_team_events_team ON harness_team_events (team_id, seq)",
        "CREATE INDEX IF NOT EXISTS ix_harness_knowledge_project ON harness_knowledge (project_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_harness_knowledge_source ON harness_knowledge (source_session_id)",
        "CREATE INDEX IF NOT EXISTS ix_harness_knowledge_team ON harness_knowledge (source_team_id)",
    ):
        await _ddl(_idx_sql, "097 Harness P1 索引")
    # ── 098 Harness 全域化：会话域、AI 洞察缓存、变更记录、批次分享 ──
    for _col_sql in (
        "ALTER TABLE harness_sessions ADD COLUMN IF NOT EXISTS surface VARCHAR(16) NOT NULL DEFAULT 'tasks'",
        "ALTER TABLE harness_sessions ADD COLUMN IF NOT EXISTS context JSONB",
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS share_token VARCHAR(64)",
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS share_created_at TIMESTAMPTZ",
    ):
        await _ddl(_col_sql, "098 Harness 全域化字段迁移")
    await _ddl(
        "CREATE TABLE IF NOT EXISTS harness_insights ("
        "id BIGSERIAL PRIMARY KEY, project_id INTEGER NOT NULL DEFAULT 0, "
        "surface VARCHAR(16) NOT NULL DEFAULT 'tasks', entity_id VARCHAR(64) NOT NULL DEFAULT '', "
        "kind VARCHAR(32) NOT NULL DEFAULT 'digest', content JSONB NOT NULL DEFAULT '{}'::jsonb, "
        "source VARCHAR(16) NOT NULL DEFAULT 'rule', model VARCHAR(128), "
        "generated_at TIMESTAMPTZ NOT NULL DEFAULT now(), expires_at TIMESTAMPTZ, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_harness_insights_scope UNIQUE (project_id, surface, entity_id, kind))",
        "098 页面洞察缓存表",
    )
    await _ddl(
        "CREATE TABLE IF NOT EXISTS harness_changes ("
        "id BIGSERIAL PRIMARY KEY, project_id INTEGER, "
        "entity_type VARCHAR(32) NOT NULL DEFAULT '', entity_id VARCHAR(64) NOT NULL DEFAULT '', "
        "action VARCHAR(32) NOT NULL DEFAULT 'update', session_id VARCHAR(32), "
        "summary TEXT NOT NULL DEFAULT '', before JSONB, after JSONB, "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now())",
        "098 Harness 变更记录表",
    )
    for _idx_sql in (
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_run_batches_share_token ON run_batches (share_token)",
        "CREATE INDEX IF NOT EXISTS ix_harness_insights_project_surface ON harness_insights (project_id, surface, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_harness_changes_entity ON harness_changes (entity_type, entity_id, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_harness_changes_project ON harness_changes (project_id, created_at)",
    ):
        await _ddl(_idx_sql, "098 Harness 全域化索引")
    await _ddl(
        "CREATE INDEX IF NOT EXISTS ix_queued_jobs_created_by ON queued_jobs (created_by)",
        "065 队列任务创建人索引",
    )
    await _ddl(
        "ALTER TABLE recording_sessions ADD COLUMN IF NOT EXISTS events_data TEXT",
        "recording_sessions.events_data 迁移",
    )
    await _ddl(
        "ALTER TABLE test_runs ALTER COLUMN case_id DROP NOT NULL",
        "test_runs.case_id DROP NOT NULL 迁移",
    )
    for _col_sql in (
        "ALTER TABLE gen_sessions ADD COLUMN IF NOT EXISTS user_id INTEGER",
        "ALTER TABLE gen_sessions ADD COLUMN IF NOT EXISTS progress INTEGER DEFAULT 0",
        "ALTER TABLE gen_sessions ADD COLUMN IF NOT EXISTS progress_message VARCHAR(500)",
        "ALTER TABLE gen_test_cases ADD COLUMN IF NOT EXISTS validation_errors TEXT",
        "ALTER TABLE gen_test_cases ADD COLUMN IF NOT EXISTS structured_steps JSONB",
    ):
        await _ddl(_col_sql, "gen 表字段迁移")
    await _ddl(
        "ALTER TABLE ai_configs ADD COLUMN IF NOT EXISTS max_context_tokens INTEGER DEFAULT 131072",
        "ai_configs.max_context_tokens 迁移",
    )
    await _ddl(
        "ALTER TABLE ai_configs ADD COLUMN IF NOT EXISTS enable_thinking BOOLEAN DEFAULT TRUE",
        "ai_configs.enable_thinking 迁移",
    )
    await _ddl(
        "ALTER TABLE test_steps ADD COLUMN IF NOT EXISTS learned_locator JSONB",
        "test_steps.learned_locator 迁移",
    )
    await _ddl(
        "ALTER TABLE test_steps ADD COLUMN IF NOT EXISTS structured_step JSONB",
        "test_steps.structured_step 迁移",
    )
    await _ddl(
        "ALTER TABLE test_steps ADD COLUMN IF NOT EXISTS cacheable BOOLEAN DEFAULT TRUE",
        "test_steps.cacheable 迁移",
    )
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS case_kind VARCHAR(32) DEFAULT 'functional'",
        "test_cases.case_kind 迁移",
    )
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS compiled_script TEXT",
        "test_cases.compiled_script 迁移",
    )
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS compiled_script_hash VARCHAR(64)",
        "test_cases.compiled_script_hash 迁移",
    )
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS compiled_at TIMESTAMPTZ",
        "test_cases.compiled_at 迁移",
    )
    # 037：验证码断点元数据（JSONB；无验证码用例为 NULL）
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS compiled_script_meta JSONB",
        "test_cases.compiled_script_meta 迁移",
    )
    # ── 039-ui-case-parameterization：UI 用例参数化与数据集绑定 ──
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS parameters JSONB",
        "test_cases.parameters 迁移",
    )
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS dataset_id INTEGER",
        "test_cases.dataset_id 迁移",
    )
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS dataset_mode VARCHAR(16) DEFAULT 'sequential'",
        "test_cases.dataset_mode 迁移",
    )
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS loop_count INTEGER DEFAULT 1",
        "test_cases.loop_count 迁移",
    )
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS fail_fast BOOLEAN DEFAULT FALSE",
        "test_cases.fail_fast 迁移",
    )
    await _ddl(
        "ALTER TABLE api_datasets ADD COLUMN IF NOT EXISTS purpose VARCHAR(16) NOT NULL DEFAULT 'api'",
        "api_datasets.purpose 迁移",
    )
    await _ddl(
        "CREATE INDEX IF NOT EXISTS ix_api_datasets_purpose ON api_datasets (purpose)",
        "api_datasets.purpose 索引",
    )
    await _ddl(
        "ALTER TABLE test_runs ADD COLUMN IF NOT EXISTS dataset_group INTEGER",
        "test_runs.dataset_group 迁移",
    )
    await _ddl(
        "ALTER TABLE test_runs ADD COLUMN IF NOT EXISTS dataset_row JSONB",
        "test_runs.dataset_row 迁移",
    )
    await _ddl(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS dataset_total INTEGER",
        "run_batches.dataset_total 迁移",
    )
    await _ddl(
        "ALTER TABLE test_cases ALTER COLUMN case_kind SET DEFAULT 'functional'",
        "test_cases.case_kind 默认值改为 functional",
    )
    # ── 029-api-testing：接口测试扩列（新表由 create_all 建立）──
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS api_spec JSONB",
        "test_cases.api_spec 迁移",
    )
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS api_definition_id INTEGER",
        "test_cases.api_definition_id 迁移",
    )
    await _ddl(
        "ALTER TABLE api_scenarios ADD COLUMN IF NOT EXISTS share_cookie BOOLEAN DEFAULT FALSE",
        "api_scenarios.share_cookie 迁移",
    )
    await _ddl(
        "ALTER TABLE api_scenarios ADD COLUMN IF NOT EXISTS continue_on_failure BOOLEAN DEFAULT FALSE",
        "api_scenarios.continue_on_failure 迁移",
    )
    await _ddl(
        "ALTER TABLE test_runs ADD COLUMN IF NOT EXISTS display_name VARCHAR(255)",
        "test_runs.display_name 迁移",
    )
    await _ddl(
        "ALTER TABLE test_runs ALTER COLUMN case_id DROP NOT NULL",
        "test_runs.case_id 可空（场景自定义步骤）",
    )
    await _ddl(
        "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS definition_version INTEGER",
        "test_cases.definition_version 迁移",
    )
    await _ddl(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS source VARCHAR(32)",
        "run_batches.source 迁移",
    )
    await _ddl(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS source_id INTEGER",
        "run_batches.source_id 迁移",
    )
    await _ddl(
        "ALTER TABLE api_imports ADD COLUMN IF NOT EXISTS url VARCHAR(1000)",
        "api_imports.url 迁移",
    )
    await _ddl(
        "ALTER TABLE api_imports ADD COLUMN IF NOT EXISTS schedule VARCHAR(100)",
        "api_imports.schedule 迁移",
    )
    await _ddl(
        "ALTER TABLE api_imports ADD COLUMN IF NOT EXISTS mode VARCHAR(16) DEFAULT 'skip'",
        "api_imports.mode 迁移",
    )
    await _ddl(
        "ALTER TABLE api_imports ADD COLUMN IF NOT EXISTS basic_username VARCHAR(200)",
        "api_imports.basic_username 迁移",
    )
    await _ddl(
        "ALTER TABLE api_imports ADD COLUMN IF NOT EXISTS basic_password VARCHAR(200)",
        "api_imports.basic_password 迁移",
    )
    await _ddl(
        "ALTER TABLE api_imports ADD COLUMN IF NOT EXISTS module_id INTEGER",
        "api_imports.module_id 迁移",
    )
    # ── 031-api-testing-enhancements：接口测试增强扩列（3 张新表由 create_all 建立）──
    await _ddl(
        "ALTER TABLE environments ADD COLUMN IF NOT EXISTS services JSONB DEFAULT '{}'::jsonb NOT NULL",
        "environments.services 迁移",
    )
    # ── 033-api-test-maturity：接口测试成熟度增强（4 列，全部可空、零迁移）──
    await _ddl(
        "ALTER TABLE environments ADD COLUMN IF NOT EXISTS default_auth JSONB",
        "environments.default_auth 迁移",
    )
    await _ddl(
        "ALTER TABLE api_scenarios ADD COLUMN IF NOT EXISTS auth JSONB",
        "api_scenarios.auth 迁移",
    )
    await _ddl(
        "ALTER TABLE api_scenarios ADD COLUMN IF NOT EXISTS pre_script TEXT",
        "api_scenarios.pre_script 迁移",
    )
    await _ddl(
        "ALTER TABLE scheduled_tasks ADD COLUMN IF NOT EXISTS environment_id INTEGER",
        "scheduled_tasks.environment_id 迁移",
    )
    await _ddl(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS parent_batch_id INTEGER",
        "run_batches.parent_batch_id 迁移",
    )
    await _ddl(
        "ALTER TABLE environments ADD COLUMN IF NOT EXISTS variables JSONB DEFAULT '[]'::jsonb",
        "environments.variables 迁移",
    )
    await _ddl(
        "ALTER TABLE environments ADD COLUMN IF NOT EXISTS headers JSONB DEFAULT '[]'::jsonb",
        "environments.headers 迁移",
    )
    await _ddl(
        "ALTER TABLE gen_sessions ADD COLUMN IF NOT EXISTS session_kind VARCHAR(16) DEFAULT 'doc'",
        "gen_sessions.session_kind 迁移",
    )
    await _ddl(
        "ALTER TABLE gen_sessions ADD COLUMN IF NOT EXISTS case_kind VARCHAR(32) DEFAULT 'ui'",
        "gen_sessions.case_kind 迁移",
    )
    # ── 034-chat-case-workbench：对话外键级联（删除对话级联删除消息；修订记录 SET NULL 保留审计）──
    await _ddl(
        "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS thinking TEXT",
        "chat_messages.thinking 迁移",
    )
    await _ddl(
        "ALTER TABLE chat_conversations ADD COLUMN IF NOT EXISTS case_kind VARCHAR(16) DEFAULT 'ui'",
        "chat_conversations.case_kind 迁移",
    )
    await _ddl(
        "ALTER TABLE chat_conversations ADD COLUMN IF NOT EXISTS environment_id INTEGER",
        "chat_conversations.environment_id 迁移",
    )
    await _ddl(
        "ALTER TABLE chat_conversations ADD COLUMN IF NOT EXISTS agent_id INTEGER",
        "chat_conversations.agent_id 迁移",
    )
    # ── 035-agent-tools-mcp：令牌范围（read/write）+ 对话来源（user/external）──
    await _ddl(
        "ALTER TABLE api_tokens ADD COLUMN IF NOT EXISTS scope VARCHAR(16)",
        "api_tokens.scope 迁移",
    )
    await _ddl(
        "ALTER TABLE chat_conversations ADD COLUMN IF NOT EXISTS source VARCHAR(16) DEFAULT 'user'",
        "chat_conversations.source 迁移",
    )
    await _ddl(
        """
        DO $$
        DECLARE
            act "char";
        BEGIN
            IF to_regclass('chat_messages') IS NOT NULL THEN
                SELECT confdeltype INTO act FROM pg_constraint
                    WHERE conname = 'chat_messages_conversation_id_fkey';
                IF act IS DISTINCT FROM 'c' THEN
                    ALTER TABLE chat_messages
                        DROP CONSTRAINT IF EXISTS chat_messages_conversation_id_fkey;
                    ALTER TABLE chat_messages
                        ADD CONSTRAINT chat_messages_conversation_id_fkey
                        FOREIGN KEY (conversation_id) REFERENCES chat_conversations(id)
                        ON DELETE CASCADE;
                END IF;
            END IF;
            IF to_regclass('case_revisions') IS NOT NULL THEN
                SELECT confdeltype INTO act FROM pg_constraint
                    WHERE conname = 'case_revisions_conversation_id_fkey';
                IF act IS DISTINCT FROM 'n' THEN
                    ALTER TABLE case_revisions
                        DROP CONSTRAINT IF EXISTS case_revisions_conversation_id_fkey;
                    ALTER TABLE case_revisions
                        ADD CONSTRAINT case_revisions_conversation_id_fkey
                        FOREIGN KEY (conversation_id) REFERENCES chat_conversations(id)
                        ON DELETE SET NULL;
                END IF;
            END IF;
        END $$;
        """,
        "034-chat FK 级联",
    )
    # ── 040-api-ai-capabilities：AI 分析缓存 + 数据集/项目 AI 元数据 ──
    await _ddl(
        """
        CREATE TABLE IF NOT EXISTS api_ai_analyses (
            id SERIAL PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            run_id INTEGER REFERENCES test_runs(id),
            case_id INTEGER REFERENCES test_cases(id),
            kind VARCHAR(16) NOT NULL,
            status VARCHAR(16) NOT NULL DEFAULT 'ready',
            input_hash VARCHAR(64),
            result JSONB,
            model VARCHAR(100),
            created_by INTEGER REFERENCES users(id),
            stale_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ DEFAULT NOW(),
            updated_at TIMESTAMPTZ DEFAULT NOW()
        )
        """,
        "api_ai_analyses 表",
    )
    await _ddl(
        "CREATE INDEX IF NOT EXISTS ix_api_ai_analyses_project_kind ON api_ai_analyses (project_id, kind)",
        "api_ai_analyses project/kind 索引",
    )
    await _ddl(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_api_ai_analysis_run_kind ON api_ai_analyses (run_id, kind) WHERE run_id IS NOT NULL",
        "api_ai_analyses run/kind 唯一",
    )
    await _ddl(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_api_ai_analysis_project_kind_hash ON api_ai_analyses (project_id, kind, input_hash) WHERE input_hash IS NOT NULL",
        "api_ai_analyses project/kind/hash 唯一",
    )
    await _ddl(
        "ALTER TABLE api_datasets ADD COLUMN IF NOT EXISTS meta JSONB",
        "api_datasets.meta 迁移",
    )
    await _ddl(
        "ALTER TABLE projects ADD COLUMN IF NOT EXISTS ai_settings JSONB",
        "projects.ai_settings 迁移",
    )
    # ── 042-quality-decisions：回归计划 / Flaky 治理 / 需求追溯 ──
    await _ddl(
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS quarantined_count INTEGER NOT NULL DEFAULT 0",
        "run_batches.quarantined_count 迁移",
    )
    await _ddl(
        """
        CREATE TABLE IF NOT EXISTS quality_regression_plans (
            id SERIAL PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            name VARCHAR(200) NOT NULL,
            description TEXT,
            environment_id INTEGER REFERENCES environments(id),
            agent_id INTEGER REFERENCES agent_definitions(id),
            items JSONB NOT NULL DEFAULT '[]'::jsonb,
            created_by INTEGER REFERENCES users(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_batch_id INTEGER REFERENCES run_batches(id)
        )
        """,
        "quality_regression_plans 表",
    )
    await _ddl(
        "CREATE INDEX IF NOT EXISTS ix_quality_regression_plans_project ON quality_regression_plans (project_id, created_at DESC)",
        "quality_regression_plans project 索引",
    )
    await _ddl(
        """
        CREATE TABLE IF NOT EXISTS quality_flaky_states (
            id SERIAL PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            case_id INTEGER NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
            status VARCHAR(16) NOT NULL DEFAULT 'candidate',
            sample_runs INTEGER NOT NULL DEFAULT 0,
            passed INTEGER NOT NULL DEFAULT 0,
            failed INTEGER NOT NULL DEFAULT 0,
            consecutive_passes INTEGER NOT NULL DEFAULT 0,
            last_failed_at TIMESTAMPTZ,
            last_checked_at TIMESTAMPTZ,
            reason TEXT,
            last_batch_id INTEGER REFERENCES run_batches(id),
            created_by INTEGER REFERENCES users(id),
            updated_by INTEGER REFERENCES users(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        "quality_flaky_states 表",
    )
    await _ddl(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_quality_flaky_case ON quality_flaky_states (case_id)",
        "quality_flaky_states case 唯一",
    )
    await _ddl(
        "CREATE INDEX IF NOT EXISTS ix_quality_flaky_project_status ON quality_flaky_states (project_id, status)",
        "quality_flaky_states project/status 索引",
    )
    await _ddl(
        """
        CREATE TABLE IF NOT EXISTS quality_requirements (
            id SERIAL PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            name VARCHAR(300) NOT NULL,
            module_id INTEGER REFERENCES modules(id),
            source VARCHAR(16) NOT NULL DEFAULT 'manual',
            source_session_id VARCHAR(64),
            description TEXT,
            status VARCHAR(16) NOT NULL DEFAULT 'active',
            created_by INTEGER REFERENCES users(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        "quality_requirements 表",
    )
    await _ddl(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_quality_requirement_project_name ON quality_requirements (project_id, name)",
        "quality_requirements project/name 唯一",
    )
    await _ddl(
        "CREATE INDEX IF NOT EXISTS ix_quality_requirements_project_module ON quality_requirements (project_id, module_id)",
        "quality_requirements project/module 索引",
    )
    await _ddl(
        """
        CREATE TABLE IF NOT EXISTS quality_requirement_links (
            id SERIAL PRIMARY KEY,
            requirement_id INTEGER NOT NULL REFERENCES quality_requirements(id) ON DELETE CASCADE,
            case_id INTEGER NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
            case_kind VARCHAR(16) NOT NULL DEFAULT 'ui',
            source VARCHAR(16) NOT NULL DEFAULT 'manual',
            created_by INTEGER REFERENCES users(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        "quality_requirement_links 表",
    )
    await _ddl(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_quality_requirement_case ON quality_requirement_links (requirement_id, case_id)",
        "quality_requirement_links 唯一",
    )
    await _ddl(
        "CREATE INDEX IF NOT EXISTS ix_quality_requirement_links_case ON quality_requirement_links (case_id)",
        "quality_requirement_links case 索引",
    )
    # 046：Java 接口自动提取与变更触发
    await _ddl(
        """
        CREATE TABLE IF NOT EXISTS code_repo_bindings (
            id SERIAL PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            repo_url VARCHAR(500) NOT NULL,
            branch VARCHAR(200) NOT NULL DEFAULT 'main',
            auth_type VARCHAR(16) NOT NULL DEFAULT 'https_token',
            auth_secret TEXT,
            sync_mode VARCHAR(16) NOT NULL DEFAULT 'scheduled',
            sync_interval_minutes INTEGER NOT NULL DEFAULT 30,
            extractor VARCHAR(32) NOT NULL DEFAULT 'auto',
            openapi_url VARCHAR(500),
            source_root VARCHAR(300),
            last_sync_at TIMESTAMPTZ,
            last_commit VARCHAR(64),
            last_error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        "code_repo_bindings 表",
    )
    await _ddl(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_code_repo_binding_project ON code_repo_bindings (project_id)",
        "code_repo_bindings 项目唯一",
    )
    # 046 v2：项目级确认窗口与全量校准间隔
    await _ddl(
        "ALTER TABLE code_repo_bindings ADD COLUMN IF NOT EXISTS confirm_window_minutes INTEGER",
        "code_repo_bindings.confirm_window_minutes",
    )
    await _ddl(
        "ALTER TABLE code_repo_bindings ADD COLUMN IF NOT EXISTS full_sync_every INTEGER NOT NULL DEFAULT 10",
        "code_repo_bindings.full_sync_every",
    )
    # 063：同步后自动生成接口用例开关
    await _ddl(
        "ALTER TABLE code_repo_bindings ADD COLUMN IF NOT EXISTS auto_generate_cases BOOLEAN NOT NULL DEFAULT FALSE",
        "code_repo_bindings.auto_generate_cases",
    )
    await _ddl(
        """
        CREATE TABLE IF NOT EXISTS api_sync_records (
            id SERIAL PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            trigger VARCHAR(16) NOT NULL DEFAULT 'manual',
            started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            finished_at TIMESTAMPTZ,
            base_commit VARCHAR(64),
            head_commit VARCHAR(64),
            added INTEGER NOT NULL DEFAULT 0,
            updated INTEGER NOT NULL DEFAULT 0,
            removed INTEGER NOT NULL DEFAULT 0,
            status VARCHAR(16) NOT NULL DEFAULT 'success',
            error TEXT,
            details JSONB DEFAULT '{}'::jsonb
        )
        """,
        "api_sync_records 表",
    )
    await _ddl(
        "CREATE INDEX IF NOT EXISTS ix_api_sync_records_project ON api_sync_records (project_id, started_at DESC)",
        "api_sync_records 索引",
    )
    # 046 v2：同步取消标记
    await _ddl(
        "ALTER TABLE api_sync_records ADD COLUMN IF NOT EXISTS cancel_requested BOOLEAN NOT NULL DEFAULT FALSE",
        "api_sync_records.cancel_requested",
    )
    await _ddl(
        "ALTER TABLE api_sync_records ADD COLUMN IF NOT EXISTS cancelled_at TIMESTAMPTZ",
        "api_sync_records.cancelled_at",
    )
    await _ddl(
        """
        CREATE TABLE IF NOT EXISTS api_change_triggers (
            id SERIAL PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            from_commit VARCHAR(64),
            to_commit VARCHAR(64),
            plan_id INTEGER REFERENCES quality_regression_plans(id) ON DELETE SET NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            deadline_at TIMESTAMPTZ NOT NULL,
            claimed_at TIMESTAMPTZ,
            retry_at TIMESTAMPTZ,
            retry_count INTEGER NOT NULL DEFAULT 0,
            decided_at TIMESTAMPTZ,
            decided_by INTEGER REFERENCES users(id),
            decision VARCHAR(20),
            reason TEXT,
            case_count INTEGER NOT NULL DEFAULT 0,
            batch_id INTEGER REFERENCES run_batches(id),
            affected JSONB NOT NULL DEFAULT '[]'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        "api_change_triggers 表",
    )
    await _ddl(
        "CREATE INDEX IF NOT EXISTS ix_api_change_triggers_status ON api_change_triggers (status, deadline_at)",
        "api_change_triggers 状态索引",
    )
    for _col, _ddl_sql in (
        ("source_file", "VARCHAR(500)"),
        ("source_line", "INTEGER"),
        ("source_symbol", "VARCHAR(300)"),
        ("extractor", "VARCHAR(32)"),
        ("confidence", "VARCHAR(16)"),
        ("confidence_reason", "VARCHAR(300)"),
        ("status", "VARCHAR(16) NOT NULL DEFAULT 'active'"),
        ("manual_override", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("auto_case_generated_at", "TIMESTAMPTZ"),
    ):
        await _ddl(
            f"ALTER TABLE api_definitions ADD COLUMN IF NOT EXISTS {_col} {_ddl_sql}",
            f"api_definitions.{_col} 迁移",
        )
    await _ddl(
        """
        CREATE TABLE IF NOT EXISTS schema_patches (
            id VARCHAR(64) PRIMARY KEY,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        "schema_patches 表",
    )
    # 一次性：拆菜单后曾把全部历史用例打成 functional，导致可执行 UI 用例无法运行。
    # 将带浏览器操作语义步骤的用例恢复为 ui（可执行）。
    try:
        if AsyncSessionLocal is not None:
            async with AsyncSessionLocal() as db:
                from sqlalchemy import text as _t
                done_restore = (
                    await db.execute(
                        _t("SELECT 1 FROM schema_patches WHERE id = 'case_kind_restore_ui_browser_steps'")
                    )
                ).scalar()
                if not done_restore:
                    result = await db.execute(
                        _t(
                            """
                            UPDATE test_cases tc
                            SET case_kind = 'ui'
                            WHERE tc.case_kind = 'functional'
                              AND EXISTS (
                                SELECT 1 FROM test_steps s
                                WHERE s.case_id = tc.id
                                  AND (
                                    s.structured_step IS NOT NULL
                                    OR s.description ~ '(点击|进入|打开|输入|填写|选择|勾选|上传|登录|跳转|等待|查看|断言|hover|navigate|click|fill|type|select|upload)'
                                  )
                              )
                            """
                        )
                    )
                    await db.execute(
                        _t(
                            "INSERT INTO schema_patches (id) VALUES ('case_kind_restore_ui_browser_steps') "
                            "ON CONFLICT (id) DO NOTHING"
                        )
                    )
                    await db.commit()
                    logger.info(
                        "历史浏览器步骤用例已恢复为 ui，rowcount=%s",
                        result.rowcount,
                    )
                # 一次性：生成页 P0/P1/P2 导入时未映射，全落成 medium；按 gen_test_cases 标题回填
                done_pri = (
                    await db.execute(
                        _t("SELECT 1 FROM schema_patches WHERE id = 'priority_backfill_from_gen'")
                    )
                ).scalar()
                if not done_pri:
                    from app.gen.adapter import normalize_priority_to_storage
                    rows = (
                        await db.execute(
                            _t(
                                "SELECT tc.id, g.priority FROM test_cases tc "
                                "JOIN gen_test_cases g ON g.title = tc.name "
                                "WHERE g.priority IS NOT NULL AND TRIM(g.priority) <> ''"
                            )
                        )
                    ).all()
                    updated = 0
                    for tc_id, gen_pri in rows:
                        stored = normalize_priority_to_storage(gen_pri)
                        await db.execute(
                            _t("UPDATE test_cases SET priority = :p WHERE id = :id"),
                            {"p": stored, "id": tc_id},
                        )
                        updated += 1
                    await db.execute(
                        _t(
                            "INSERT INTO schema_patches (id) VALUES ('priority_backfill_from_gen') "
                            "ON CONFLICT (id) DO NOTHING"
                        )
                    )
                    await db.commit()
                    logger.info(
                        "用例优先级已按生成结果回填，matched=%s",
                        updated,
                    )
                # 一次性：UI 用例缺 structured_step 时用 Instant 描述尽力回填
                # v5：兼容 jsonb 字面 null（历史写入），并覆盖进入/关窗等解析增强
                done_ss = (
                    await db.execute(
                        _t("SELECT 1 FROM schema_patches WHERE id = 'structured_step_backfill_ui_v5'")
                    )
                ).scalar()
                if not done_ss:
                    from core.step_normalize import parse_instant_to_structured

                    rows = (
                        await db.execute(
                            _t(
                                "SELECT s.id, s.description FROM test_steps s "
                                "JOIN test_cases tc ON tc.id = s.case_id "
                                "WHERE tc.case_kind = 'ui' "
                                "AND ("
                                "  s.structured_step IS NULL "
                                "  OR s.structured_step::jsonb = 'null'::jsonb "
                                "  OR s.structured_step::jsonb = '{}'::jsonb"
                                ") "
                                "AND s.description IS NOT NULL "
                                "AND TRIM(s.description) <> ''"
                            )
                        )
                    ).all()
                    filled = 0
                    for step_id, desc in rows:
                        parsed = parse_instant_to_structured(desc or "")
                        if not parsed:
                            continue
                        await db.execute(
                            _t(
                                "UPDATE test_steps SET structured_step = CAST(:ss AS jsonb) "
                                "WHERE id = :id"
                            ),
                            {"ss": __import__("json").dumps(parsed, ensure_ascii=False), "id": step_id},
                        )
                        filled += 1
                    await db.execute(
                        _t(
                            "INSERT INTO schema_patches (id) VALUES ('structured_step_backfill_ui_v5') "
                            "ON CONFLICT (id) DO NOTHING"
                        )
                    )
                    await db.commit()
                    logger.info(
                        "UI structured_step Instant 回填完成(v5)，filled=%s scanned=%s",
                        filled,
                        len(rows),
                    )
    except Exception:
        logger.warning("case_kind 历史数据回填失败（非关键，继续）", exc_info=True)
    try:
        async with engine.connect() as conn:
            await conn.execution_options(isolation_level="AUTOCOMMIT")
            await conn.execute(text("""
                CREATE TABLE IF NOT EXISTS prompt_templates (
                    id              SERIAL PRIMARY KEY,
                    key             VARCHAR(100) NOT NULL,
                    name            VARCHAR(200) NOT NULL,
                    category        VARCHAR(50) NOT NULL,
                    content         TEXT NOT NULL,
                    variables       JSONB NOT NULL DEFAULT '[]',
                    version         INTEGER NOT NULL DEFAULT 1,
                    is_active       BOOLEAN NOT NULL DEFAULT false,
                    description     TEXT,
                    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    UNIQUE(key, version)
                )
            """))
    except Exception:
        logger.warning("prompt_templates 表创建失败（非关键错误，继续）", exc_info=True)
    try:
        async with engine.connect() as conn:
            await conn.execution_options(isolation_level="AUTOCOMMIT")
            await conn.execute(text("""
                CREATE TABLE IF NOT EXISTS agent_definitions (
                    id              SERIAL PRIMARY KEY,
                    name            VARCHAR(100) NOT NULL UNIQUE,
                    agent_type      VARCHAR(50) NOT NULL,
                    description     TEXT DEFAULT '',
                    skills          JSONB NOT NULL DEFAULT '[]',
                    llm_config      JSONB NOT NULL DEFAULT '{}',
                    prompt_overrides JSONB NOT NULL DEFAULT '{}',
                    is_active       INTEGER NOT NULL DEFAULT 0,
                    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """))
    except Exception:
        logger.warning("agent_definitions 表创建失败（非关键错误，继续）", exc_info=True)

    # ── agent_definitions 列迁移 ────────────────────────────────────────
    await _ddl(
        "ALTER TABLE agent_definitions ADD COLUMN IF NOT EXISTS system_prompt TEXT",
        "agent_definitions.system_prompt 迁移",
    )
    await _ddl(
        "ALTER TABLE agent_definitions ADD COLUMN IF NOT EXISTS tools JSONB DEFAULT '[]'",
        "agent_definitions.tools 迁移",
    )
    await _ddl(
        "ALTER TABLE agent_definitions ADD COLUMN IF NOT EXISTS goal TEXT DEFAULT ''",
        "agent_definitions.goal 迁移",
    )
    await _ddl(
        "ALTER TABLE agent_definitions ADD COLUMN IF NOT EXISTS constraints JSONB DEFAULT '[]'",
        "agent_definitions.constraints 迁移",
    )
    await _ddl(
        "ALTER TABLE agent_definitions ADD COLUMN IF NOT EXISTS thinking_config JSONB DEFAULT '{}'",
        "agent_definitions.thinking_config 迁移",
    )

    # ── agent_runs 相关表创建 ────────────────────────────────────────────
    for _label, _sql in (
        ("agent_runs 表创建", """
            CREATE TABLE IF NOT EXISTS agent_runs (
                id                  SERIAL PRIMARY KEY,
                agent_definition_id INTEGER NOT NULL REFERENCES agent_definitions(id) ON DELETE CASCADE,
                case_id             INTEGER REFERENCES test_cases(id) ON DELETE SET NULL,
                status              VARCHAR(50) NOT NULL DEFAULT 'pending',
                goal                JSONB NOT NULL DEFAULT '{}',
                result              JSONB,
                partial_results     JSONB NOT NULL DEFAULT '[]',
                turns_used          INTEGER NOT NULL DEFAULT 0,
                started_at          TIMESTAMPTZ,
                completed_at        TIMESTAMPTZ,
                duration_ms         INTEGER,
                error               TEXT,
                idempotency_key     VARCHAR(255) UNIQUE,
                created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """),
        ("harness_messages 表创建", """
            CREATE TABLE IF NOT EXISTS harness_messages (
                id              SERIAL PRIMARY KEY,
                run_id          INTEGER NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
                turn_number     INTEGER NOT NULL,
                role            VARCHAR(20) NOT NULL,
                content         TEXT NOT NULL,
                tool_calls      JSONB,
                token_count     INTEGER DEFAULT 0,
                created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """),
        ("agent_tool_calls 表创建", """
            CREATE TABLE IF NOT EXISTS agent_tool_calls (
                id              SERIAL PRIMARY KEY,
                run_id          INTEGER NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
                turn_number     INTEGER NOT NULL,
                tool_name       VARCHAR(200) NOT NULL,
                tool_args       JSONB NOT NULL DEFAULT '{}',
                tool_result     JSONB,
                success         INTEGER NOT NULL DEFAULT 1,
                error_message   TEXT,
                duration_ms     INTEGER,
                created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """),
        ("agent_run_snapshots 表创建", """
            CREATE TABLE IF NOT EXISTS agent_run_snapshots (
                id              SERIAL PRIMARY KEY,
                run_id          INTEGER NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
                turn_number     INTEGER NOT NULL,
                context_json    JSONB NOT NULL,
                compressed_count INTEGER DEFAULT 0,
                token_count     INTEGER DEFAULT 0,
                created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """),
    ):
        await _ddl(_sql, _label)
