# app/main.py
import asyncio
from contextlib import asynccontextmanager
import json as _json
import logging
import os
import secrets
import uuid

from fastapi import FastAPI, Request, Response, WebSocket
from fastapi import WebSocketDisconnect
from sqlalchemy import select, text, func
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from core.log_setup import setup_logging, set_request_id, get_request_id

_settings = get_settings()
setup_logging(level=_settings.log_level, fmt=_settings.log_format)

logger = logging.getLogger(__name__)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, JSONResponse

from .routers import project_router, testcase_router, module_router, report_router, config_router, environment_router, scheduler_router, agent_router, metrics_router
from .routers import auth_router, user_router, audit_router, agent_router as mgmt_agent_router, gen_router, recordings_router, notification_router, setup_router, agent_definition_router, agent_run_router, suite_router
from .routers import api_test as api_test_router
from .routers import job_router
from .routers import chat as chat_router
from .routers import quality as quality_router
from .routers import plan_router, comment_router, case_review_router, visual_router, ui_page_router, impact_router, data_pool_router, virtual_service_router, search_router, element_router, debug_router, webhook_router, harness_router
from .routers import agent_harness_router
from app.config import get_settings
from app.websocket import websocket_logs

settings = get_settings()
APP_HOST = settings.app_host
APP_PORT = settings.app_port

if not settings.session_secret_key:
    logger.warning(
        "SESSION_SECRET_KEY 未设置！生产环境中请务必设置该值，"
        "否则 session 签名的安全性无法保证。开发环境可忽略此警告。"
    )
import app.database as db_mod
from app.database import Base, init_db_engine
from app import db_models
import uvicorn

try:
    from agent.router import router as agent_router
    AGENT_SUPPORT = True
except ImportError:
    AGENT_SUPPORT = False
    logger.warning("Agent support not available")


# ── Agent Run WebSocket 管理器（T012）────────────────────────────────────────


class AgentRunWSManager:
    """Agent 运行实时观察 WebSocket 管理器。

    与 LogWebSocketManager 模式一致，但专门用于 agent_runs：
    - 客户端通过 /ws/agent-runs/{run_id} 连接
    - 后端通过 send_status() 推送状态更新
    """

    def __init__(self):
        self._connections: dict[int, set[WebSocket]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket, run_id: int) -> None:
        await websocket.accept()
        async with self._lock:
            if run_id not in self._connections:
                self._connections[run_id] = set()
            self._connections[run_id].add(websocket)
        await self._send_to(websocket, {"type": "connected", "run_id": run_id})

    async def disconnect(self, websocket: WebSocket, run_id: int) -> None:
        async with self._lock:
            s = self._connections.get(run_id)
            if s:
                s.discard(websocket)
                if not s:
                    del self._connections[run_id]

    async def send_status(self, run_id: int, data: dict) -> None:
        async with self._lock:
            conns = list(self._connections.get(run_id, set()))
        for ws in conns:
            await self._send_to(ws, data)

    async def _send_to(self, ws: WebSocket, data: dict) -> None:
        try:
            await ws.send_text(_json.dumps(data, ensure_ascii=False))
        except (RuntimeError, ConnectionError):
            await self.disconnect(ws, data.get("run_id", 0))


agent_run_ws = AgentRunWSManager()


async def _recover_orphaned_agent_runs():
    """启动时恢复孤儿 agent_runs：将卡在 'running' 状态的记录标记为 'failed'。

    该函数在 _run_startup_init 中调用，确保服务重启后不会遗留假 running 状态的记录。
    """
    try:
        from app.database import AsyncSessionLocal
        if AsyncSessionLocal is None:
            return
        async with AsyncSessionLocal() as db:
            from sqlalchemy import update as sa_update
            from app import db_models
            result = await db.execute(
                sa_update(db_models.AgentRun)
                .where(db_models.AgentRun.status == "running")
                .values(
                    status="failed",
                    error="服务重启，运行被中断",
                    completed_at=func.now(),
                )
            )
            await db.commit()
            count = result.rowcount
            if count:
                logger.info("已恢复 %d 条孤儿 agent_run 记录（running → failed）", count)
    except Exception as exc:
        logger.warning("孤儿 agent_run 恢复失败: %s", exc, exc_info=True)


async def _recover_interrupted_browse_cards():
    """启动时恢复被中断的浏览器探索卡片（034 迭代）：

    探索由进程内 asyncio 任务执行，服务重启会中断任务 —— 卡片若不收敛会
    永远显示"探索中"。这里把状态为 running 的 browse 卡片标记为 failed。
    """
    try:
        from app.database import AsyncSessionLocal
        if AsyncSessionLocal is None:
            return
        from sqlalchemy import select as sa_select

        from app.crud import chat as chat_crud
        from app.models.chat import ChatMessage

        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(sa_select(ChatMessage).where(ChatMessage.cards.isnot(None)))
            ).scalars().all()
            recovered = 0
            for m in rows:
                cards = [
                    dict(c) if isinstance(c, dict) else c for c in (m.cards or [])
                ]
                dirty = False
                for c in cards:
                    if (
                        isinstance(c, dict)
                        and c.get("type") == "browse"
                        and c.get("status") == "running"
                    ):
                        c["status"] = "failed"
                        base = str(c.get("summary") or "").strip()
                        c["summary"] = (base + " " if base else "") + "（服务重启，探索被中断）"
                        dirty = True
                if dirty:
                    await chat_crud.update_message_cards(db, m, cards)
                    recovered += 1
            if recovered:
                logger.info("已恢复 %d 条被中断的浏览器探索卡片（running → failed）", recovered)
    except Exception as exc:
        logger.warning("浏览器探索卡片恢复失败: %s", exc, exc_info=True)


def _decrypt_secret_value(value: str) -> str:
    """解密 ``enc:v1:<fernet>``（app/security/secret_vars.py 的历史格式）。"""
    from app.security.secret_vars import SECRET_PREFIX, decrypt_secret_value

    text = str(value or "")
    if text.startswith(SECRET_PREFIX):
        return str(decrypt_secret_value(text))
    return text


async def _migrate_secrets_to_plaintext() -> None:
    """2026-09-30 决策：敏感值**落库明文**（仅显示打码）——把历史密文幂等解密回明文。

    覆盖：environments.variables / api_scenarios.variables（enc:v1: 前缀）、ai_configs.api_key（gAAAAA Fernet）。
    幂等（明文跳过）· 单行失败仅 warning（密钥已更换的历史行无法解密，保留原样）· 绝不阻断启动。
    """
    try:
        from sqlalchemy import select

        from app import db_models as _m
        from app.database import AsyncSessionLocal
        from app.security.encryption import decrypt_value
        from app.security.secret_vars import is_encrypted

        changed_rows = 0
        failed_rows = 0

        async with AsyncSessionLocal() as _db:
            for model in (_m.Environment, _m.ApiScenario):
                rows = list((await _db.execute(select(model))).scalars().all())
                for row in rows:
                    items = row.variables or []
                    if not any(isinstance(i, dict) and is_encrypted(i.get("value")) for i in items):
                        continue
                    try:
                        row.variables = [
                            {**i, "value": _decrypt_secret_value(i["value"])}
                            if isinstance(i, dict) and is_encrypted(i.get("value"))
                            else i
                            for i in items
                        ]
                        changed_rows += 1
                    except Exception:  # noqa: BLE001 - 单行失败保留原样
                        failed_rows += 1
                        logger.warning(
                            "明文迁移失败（保留原密文）%s id=%s", model.__tablename__,
                            getattr(row, "id", "?"), exc_info=True,
                        )

            ai_rows = list((await _db.execute(select(_m.AIConfig))).scalars().all())
            for row in ai_rows:
                if row.api_key and str(row.api_key).startswith("gAAAAA"):
                    try:
                        plain = decrypt_value(row.api_key)
                        # decrypt_value 对失败会原样返回密文（warning）——只有真的解开了才算成功迁移
                        if plain and not str(plain).startswith("gAAAAA"):
                            row.api_key = plain
                            changed_rows += 1
                        else:
                            failed_rows += 1
                    except Exception:  # noqa: BLE001
                        failed_rows += 1
                        logger.warning(
                            "AI key 明文迁移失败（保留原密文，可在界面重新保存）id=%s",
                            getattr(row, "id", "?"), exc_info=True,
                        )
            if changed_rows:
                await _db.commit()
        if changed_rows or failed_rows:
            logger.info("明文迁移完成：解密 %s 行，失败保留 %s 行", changed_rows, failed_rows)
    except Exception:  # noqa: BLE001 - 迁移失败不阻断启动
        logger.warning("明文迁移失败（跳过）", exc_info=True)


async def _run_startup_init():
    """Run async DB initialization at startup (not at import time)."""
    import app.database as db_mod
    if db_mod.engine is None:
        if not await db_mod.init_db_engine():
            logger.warning("数据库未配置，跳过初始化（进入配置模式）")
            return

    engine = db_mod.engine
    AsyncSessionLocal = db_mod.AsyncSessionLocal

    if os.getenv("DISABLE_CREATE_ALL", "false").lower() != "true":
        async with engine.begin() as conn:
            await conn.run_sync(db_mod.Base.metadata.create_all)
    else:
        logger.info("DISABLE_CREATE_ALL=true，跳过 create_all（请确保已执行 alembic upgrade head）")

    # ========== 数据库字段迁移 ==========
    # 这些迁移在引擎就绪后始终执行（不与 DISABLE_CREATE_ALL 关联）
    engine = db_mod.engine
    if engine is None:
        # 防御：引擎仍未就绪时直接读取配置创建独立连接
        url = db_mod._resolve_database_url()
        if url:
            _tmp_engine = None
            try:
                from sqlalchemy.ext.asyncio import create_async_engine
                _tmp_engine = create_async_engine(url)
                engine = _tmp_engine
            except Exception:
                pass
    if engine is None:
        logger.warning("数据库引擎不可用，跳过字段迁移")
    else:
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

        # ── 种子提示词 + 默认 Agent（与参考环境一致）────────────────────────
        try:
            async with AsyncSessionLocal() as _prompt_db:
                from app.seed_defaults import seed_defaults
                await seed_defaults(_prompt_db)
        except Exception:
            logger.warning("种子提示词/Agent 写入失败（非关键错误，继续）", exc_info=True)

    from app.auth import hash_password

    async with AsyncSessionLocal() as _init_db:
        try:
            existing = await _init_db.execute(
                select(db_models.User).where(
                    db_models.User.username == settings.default_admin_username
                )
            )
            if not existing.scalar_one_or_none():
                _admin_password = (
                    os.getenv("DEFAULT_ADMIN_PASSWORD")
                    or getattr(settings, "default_admin_password", "")
                    or ""
                ).strip()
                _generated_password = not _admin_password
                if _generated_password:
                    _admin_password = secrets.token_urlsafe(12)
                admin = db_models.User(
                    username=settings.default_admin_username,
                    password_hash=hash_password(_admin_password),
                    role="admin",
                    status="active",
                    must_change_password=True,
                )
                _init_db.add(admin)
                await _init_db.commit()
                if _generated_password:
                    logger.warning(
                        "默认管理员已创建: %s，初始密码: %s（首次登录须改密；可通过 DEFAULT_ADMIN_PASSWORD 指定）",
                        settings.default_admin_username,
                        _admin_password,
                    )
                else:
                    logger.info("默认管理员已创建: %s", settings.default_admin_username)

            # 补种缺失的提示词 / Agent（幂等；首次 setup 已种过则跳过）
            from app.seed_defaults import seed_defaults
            await seed_defaults(_init_db)

            await _init_db.commit()
        except Exception:
            await _init_db.rollback()
            raise

    # Check for missing columns across all models and add them
    try:
        # 勿在此函数内再 import text：会遮蔽模块级 text，导致前面全部 DDL 报 UnboundLocalError
        from sqlalchemy import inspect
        from app.models.project import Environment
        async with engine.connect() as _conn:
            def _check_cols(sync_conn):
                insp = inspect(sync_conn)
                cols = {c["name"] for c in insp.get_columns("environments")}
                missing = []
                for col in Environment.__table__.c:
                    if col.name not in cols:
                        missing.append(col.name)
                for name in missing:
                    col_type = "JSON"  # cookies is JSON
                    sync_conn.execute(text(
                        f"ALTER TABLE environments ADD COLUMN {name} {col_type}"
                    ))
                    logger.info("已补列: environments.%s", name)
            await _conn.run_sync(_check_cols)
    except Exception as _e:
        logger.warning("列迁移失败: %s", _e, exc_info=True)

    # Clean up expired sessions at startup
    from app.auth import cleanup_expired_sessions
    async with db_mod.AsyncSessionLocal() as _cleanup_db:
        try:
            await cleanup_expired_sessions(_cleanup_db)
            logger.info("过期会话清理完成")
        except SQLAlchemyError as _e:
            logger.warning("过期会话清理失败: %s", _e, exc_info=True)

    # 062：worker 心跳（恢复过滤与调度选主依赖）
    try:
        from app.services.worker_registry import heartbeat_once, start_worker_heartbeat

        async with db_mod.AsyncSessionLocal() as _hb_db:
            await heartbeat_once(_hb_db)
        await start_worker_heartbeat()
    except Exception as _hb_exc:  # noqa: BLE001
        logger.warning("worker 心跳启动失败: %s", _hb_exc)
    try:
        from app.services.queue_worker import start_queue_worker

        # 067：独立 executor 模式下 API 进程只入队，不消费队列
        if getattr(settings, "queue_consumer_enabled", True):
            await start_queue_worker()
    except Exception as _q_exc:  # noqa: BLE001
        logger.warning("队列 worker 启动失败: %s", _q_exc)

    # 092：内置 Agent Profile 种子 + 中断会话收敛
    try:
        from app.services.agent_harness import seed_builtin_profiles

        async with db_mod.AsyncSessionLocal() as _agent_db:
            await seed_builtin_profiles(_agent_db)
        from core.agent_harness.runner import recover_agent_sessions

        _interrupted = await recover_agent_sessions()
        if _interrupted:
            logger.info("Agent 中断会话已标记 interrupted: %s", _interrupted)
    except Exception as _agent_exc:  # noqa: BLE001
        logger.warning("Agent Harness 初始化失败: %s", _agent_exc, exc_info=True)

    # 恢复孤儿 agent_runs（服务重启后清理假 running 状态）
    await _recover_orphaned_agent_runs()
    # 034 迭代：重启中断的浏览器探索卡片收敛（running → failed，避免假"探索中"）
    await _recover_interrupted_browse_cards()
    # 056 P0：收敛重启中断的批次/运行，避免永久 running/pending
    try:
        from app.services.recovery import recover_interrupted_runs

        await recover_interrupted_runs()
    except Exception as exc:  # noqa: BLE001 - 恢复失败不应阻塞服务启动
        logger.warning("中断批次/运行恢复失败: %s", exc, exc_info=True)

    _settings = None
    try:
        from app.config import get_settings as _get_settings
        from app.services.schema_guard import inspect_schema_async, is_clean

        _settings = _get_settings()
        if getattr(_settings, "schema_guard_enabled", True) and db_mod.engine is not None:
            _report = await inspect_schema_async(db_mod.engine)
            if not is_clean(_report):
                _msg = (
                    "数据库结构漂移："
                    f"缺表 {_report['missing_tables']}，"
                    f"缺列 {len(_report['missing_columns'])} 个，"
                    f"缺索引 {len(_report['missing_indexes'])} 个；"
                    "请执行 alembic upgrade head"
                )
                if getattr(_settings, "schema_guard_strict", False):
                    raise RuntimeError(_msg)
                logger.warning(_msg)
            else:
                logger.info("Schema guard：数据库结构与 ORM 一致")
    except Exception as _exc:
        if isinstance(_exc, RuntimeError) and getattr(_settings, "schema_guard_strict", False):
            raise
        logger.warning("Schema guard 检查失败：%s", _exc)

    # 031（US2 T024）：接口测试 secret 变量幂等加密回填（失败不阻断启动）
    await _migrate_secrets_to_plaintext()


async def _periodic_session_cleanup():
    """后台周期任务：每 900 秒清理一次过期会话。"""
    while True:
        await asyncio.sleep(900)
        try:
            from app.auth import cleanup_expired_sessions
            async with db_mod.AsyncSessionLocal() as _db:
                await cleanup_expired_sessions(_db)
                logger.info("周期性过期会话清理完成")
        except SQLAlchemyError as e:
            logger.warning("周期性过期会话清理失败: %s", e, exc_info=True)
        try:
            from app.routers.recordings.state import cleanup_stale_sessions
            await cleanup_stale_sessions()
        except Exception:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await _run_startup_init()
    except Exception as e:
        logger.warning("数据库初始化失败，进入配置模式: %s", e)
        logger.warning("请通过 /setup 页面配置 PostgreSQL 数据库后重启")
    cleanup_task = asyncio.create_task(_periodic_session_cleanup())

    async def _browser_idle_loop() -> None:
        """061：回收空闲用户浏览器，避免多用户场景下 Chrome 无限增长。"""
        from app.config import get_settings as _gs
        from core.browser_pool import BrowserPool

        while True:
            await asyncio.sleep(300)
            try:
                timeout = int(getattr(_gs(), "browser_idle_timeout_sec", 1800) or 0)
                if timeout > 0:
                    await BrowserPool.sweep_idle(timeout)
            except Exception:
                logger.debug("浏览器空闲回收失败", exc_info=True)

    browser_idle_task = asyncio.create_task(_browser_idle_loop())

    # ── 启动 agent 待执行轮询（跨 worker 调度） ──
    try:
        from agent.manager import agent_manager
        asyncio.create_task(agent_manager.start_poller())
        logger.info("Agent Mgmt: cross-worker pending execution poller started")
    except Exception:
        pass

    # ── 035 US4：MCP 服务端 session manager（stateless streamable HTTP） ──
    try:
        from app.routers.mcp import start_mcp_session_manager

        await start_mcp_session_manager()
        logger.info("MCP server session manager started (/mcp)")
    except Exception as e:
        logger.warning("MCP session manager 启动失败: %s", e)

    try:
        from app.scheduler import scheduler, start_scheduler

        async def _scheduled_task_executor_inner(task):
            """将定时任务分发到用例/模块/项目执行入口。"""
            from app import crud
            from app.database import AsyncSessionLocal
            from app.routers.testcase import execution as _exec

            task_type = getattr(task, "task_type", None)
            target_id = getattr(task, "target_id", None)
            if not task_type or target_id is None:
                logger.error("定时任务缺少 task_type/target_id: %s", getattr(task, "id", "?"))
                return

            async with AsyncSessionLocal() as db:
                if task_type == "testcase":
                    tc = await crud.get_test_case(db, int(target_id))
                    if not tc:
                        logger.error("定时任务用例不存在: %s", target_id)
                        return
                    from app.scheduler import task_environment_id
                    from app.services.dataset_execution import plan_batch_datasets, load_environment_values

                    env_id = task_environment_id(task)
                    # 039：UI 参数化用例按数据集展开（不再固定 total=1）
                    _env_values, _env_errors = await load_environment_values(
                        db, env_id, project_id=tc.project_id
                    )
                    if _env_errors:
                        logger.error("定时任务环境变量读取失败: %s", "; ".join(_env_errors))
                        return
                    plan = await plan_batch_datasets(
                        db, [tc], env_values=_env_values
                    ) if (tc.case_kind or "") != "api" else None
                    if plan is not None and not plan.ok:
                        logger.error("定时任务数据集预检失败: %s", "; ".join(plan.errors))
                        return
                    total = (plan.total_groups if plan and plan.total_groups else 1)
                    batch = await crud.create_run_batch(
                        db, project_id=tc.project_id, total_cases=total,
                        triggered_by=f"scheduler:{getattr(task, 'name', task.id)}",
                        source="scheduler", source_id=getattr(task, "id", None),
                    )
                    batch_id, case_id = batch.id, tc.id
                    await db.commit()
                    await _exec.run_batch_test_cases(
                        [case_id], tc.project_id, batch_id=batch_id,
                        environment_id=env_id,
                    )
                    return {"batch_id": batch_id}
                elif task_type == "module":
                    mod = await crud.get_module(db, int(target_id))
                    if not mod:
                        logger.error("定时任务模块不存在: %s", target_id)
                        return
                    cases = await crud.get_all_test_cases_for_module(db, int(target_id))
                    if not cases:
                        logger.warning("定时任务模块无用例: %s", target_id)
                        return
                    case_ids = [c.id for c in cases]
                    batch = await crud.create_run_batch(
                        db, project_id=mod.project_id, total_cases=len(case_ids),
                        triggered_by=f"scheduler:{getattr(task, 'name', task.id)}",
                        source="scheduler", source_id=getattr(task, "id", None),
                    )
                    batch_id, project_id = batch.id, mod.project_id
                    await db.commit()
                    await _exec.run_batch_test_cases(case_ids, project_id, batch_id=batch_id)
                    return {"batch_id": batch_id}
                elif task_type == "api_case":
                    # 031（US8）：定时单条用例（接口用例按 case_kind 短路到 api 执行器）
                    tc = await crud.get_test_case(db, int(target_id))
                    if not tc:
                        logger.error("定时任务用例不存在: %s", target_id)
                        return
                    # 033（US6）：环境取 environment_id 列（兼容旧 description 约定）
                    # （实测缺环境会让接口用例拿不到 baseUrl → 全部失败）
                    from app.scheduler import task_environment_id

                    env_id = task_environment_id(task)
                    batch = await crud.create_run_batch(
                        db, project_id=tc.project_id, total_cases=1,
                        triggered_by=f"scheduler:{getattr(task, 'name', task.id)}",
                        source="scheduler", source_id=getattr(task, "id", None),
                    )
                    batch_id, case_id = batch.id, tc.id
                    await db.commit()
                    await _exec.run_batch_test_cases(
                        [case_id], tc.project_id, batch_id=batch_id, environment_id=env_id
                    )
                    return {"batch_id": batch_id}
                elif task_type == "api_scenario":
                    from app.crud import api_scenario as crud_scenario
                    from core.runner._api_execution import run_scenario_batch

                    scenario = await crud_scenario.get_scenario(db, int(target_id))
                    if scenario is None:
                        logger.error("定时任务场景不存在: %s", target_id)
                        return
                    enabled = [
                        s for s in (scenario.steps or [])
                        if isinstance(s, dict) and s.get("enabled", True)
                    ]
                    if not enabled:
                        logger.warning("定时任务场景没有启用步骤: %s", target_id)
                        return
                    # 033（US6）：环境取 environment_id 列（兼容旧 description 约定）
                    from app.scheduler import task_environment_id

                    env_override = task_environment_id(task)
                    batch = await crud.create_run_batch(
                        db,
                        project_id=scenario.project_id,
                        name=f"场景：{scenario.name}",
                        total_cases=len(enabled),
                        triggered_by=f"scheduler:{getattr(task, 'name', task.id)}",
                        source="api_scenario",
                        source_id=scenario.id,
                    )
                    batch_id = batch.id
                    await db.commit()
                    await run_scenario_batch(scenario.id, batch_id, None, env_override)
                    return {"batch_id": batch_id}
                elif task_type == "api_import":
                    from app.routers.api_test.import_ import run_scheduled_import

                    await run_scheduled_import(int(target_id))
                    return {"import_id": int(target_id)}
                elif task_type == "project":
                    proj = await crud.get_project(db, int(target_id))
                    if not proj:
                        logger.error("定时任务项目不存在: %s", target_id)
                        return
                    cases = await crud.get_all_test_cases_for_project(db, int(target_id))
                    if not cases:
                        logger.warning("定时任务项目无用例: %s", target_id)
                        return
                    case_ids = [c.id for c in cases]
                    batch = await crud.create_run_batch(
                        db, project_id=int(target_id), total_cases=len(case_ids),
                        triggered_by=f"scheduler:{getattr(task, 'name', task.id)}",
                    )
                    batch_id = batch.id
                    await db.commit()
                    await _exec.run_batch_test_cases(case_ids, int(target_id), batch_id=batch_id)
                    return {"batch_id": batch_id}
                else:
                    logger.error("未知定时任务类型: %s", task_type)

        async def _scheduled_task_executor(task) -> None:
            """093：执行后统一做批次收尾（分类汇总/自愈/轮次回填）。"""
            try:
                result = await _scheduled_task_executor_inner(task)
            except Exception:
                logger.warning("定时任务执行异常: %s", getattr(task, "id", "?"), exc_info=True)
                raise
            batch_id = result.get("batch_id") if isinstance(result, dict) else None
            if batch_id:
                try:
                    from app.services.notifications import notify_batch_completed

                    await notify_batch_completed(int(batch_id), None, max_wait_seconds=1)
                except Exception:  # noqa: BLE001
                    logger.warning("定时任务批次收尾失败 batch=%s", batch_id, exc_info=True)
            return result

        scheduler.set_executor(_scheduled_task_executor)
        await start_scheduler()
        logger.info("定时调度器已启动（executor 已接线）")
    except Exception as e:
        logger.warning("定时调度器启动失败: %s", e)

    # ── 046：接口变更调度（计划到期扫描 30s / 仓库 HEAD 巡检 300s）──
    api_extract_tasks: list[asyncio.Task] = []
    try:
        from app.config import get_settings as _get_settings

        if _get_settings().api_extract_enabled:
            from app.services.api_change_plans import (
                change_plan_loop,
                repository_watch_loop,
            )

            api_extract_tasks.append(asyncio.create_task(change_plan_loop(30)))
            api_extract_tasks.append(asyncio.create_task(repository_watch_loop(300)))
            logger.info("接口变更调度已启动（计划扫描 30s / 仓库巡检 300s）")
    except Exception as e:
        logger.warning("接口变更调度启动失败: %s", e)
    yield
    for _task in api_extract_tasks:
        _task.cancel()
    for _task in api_extract_tasks:
        try:
            await _task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass
    try:
        from app.services.queue_worker import stop_queue_worker

        await stop_queue_worker()
    except Exception:
        pass
    try:
        from app.services.worker_registry import stop_worker_heartbeat

        await stop_worker_heartbeat()
    except Exception:
        pass
    try:
        from app.routers.mcp import stop_mcp_session_manager

        await stop_mcp_session_manager()
    except Exception:
        pass
    try:
        from app.routers.recordings import shutdown_recording_managers

        await shutdown_recording_managers()
    except Exception:
        logger.warning("关闭录制浏览器失败", exc_info=True)
    browser_idle_task.cancel()
    try:
        await browser_idle_task
    except asyncio.CancelledError:
        pass
    cleanup_task.cancel()
    try:
        await cleanup_task
    except asyncio.CancelledError:
        pass


app = FastAPI(
    title="UI测试自动化平台",
    description="用于管理和运行Playwright UI测试的Web平台。",
    version="1.0.0",
    lifespan=lifespan,
)

# Rate limiting
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from app.rate_limiter import limiter

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# CORS
from fastapi.middleware.cors import CORSMiddleware
origins = [o.strip() for o in settings.cors_allow_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=settings.cors_allow_credentials,
    allow_methods=settings.cors_allow_methods.split(",") if settings.cors_allow_methods != "*" else ["*"],
    allow_headers=settings.cors_allow_headers.split(",") if settings.cors_allow_headers != "*" else ["*"],
)

from app.exception_handlers import unhandled_exception_handler
app.add_exception_handler(Exception, unhandled_exception_handler)

# CSRF
from app.middleware.csrf import CSRFMiddleware, generate_csrf_token
app.add_middleware(CSRFMiddleware)

WS_AUTH_SKIP_PREFIXES = ["/api/agents/ws/"]
SETUP_PATHS = {"/setup", "/api/setup/status", "/api/setup/database"}
PUBLIC_PATHS = {"/api/auth/login", "/api/auth/login-form", "/api/auth/logout", "/health", "/docs", "/openapi.json", *SETUP_PATHS}
PROTECTED_PREFIXES = ["/api/", "/reports/"]
# 外部 webhook 用自身 token 认证，不走登录会话
PUBLIC_PREFIXES = ("/api/integrations/gitlab/",)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    is_protected = any(path.startswith(prefix) for prefix in PROTECTED_PREFIXES)
    if is_protected and path not in PUBLIC_PATHS and not path.startswith(PUBLIC_PREFIXES):
        if any(path.startswith(skip) for skip in WS_AUTH_SKIP_PREFIXES):
            return await call_next(request)
        session_id = request.cookies.get("session_id")
        if not session_id:
            # 031（US8）：CI 令牌以 `Authorization: Bearer vt_…` 传递；这里先校验令牌真实有效，
            # 避免伪造 `Bearer vt_` 头绕过中间件。端点仍由 get_current_user 校验 scope/项目范围。
            if request.headers.get("authorization", "").lower().startswith("bearer vt_"):
                if not getattr(db_mod.AsyncSessionLocal, "is_ready", False):
                    return JSONResponse(status_code=503, content={"detail": "数据库未配置"})
                from app.auth import authenticate_api_token_full

                async with db_mod.AsyncSessionLocal() as db:
                    try:
                        token_user, _token = await authenticate_api_token_full(
                            db, request.headers.get("authorization")
                        )
                    except SQLAlchemyError:
                        logger.exception("Database error validating API token — denying request")
                        return JSONResponse(status_code=503, content={"detail": "服务暂时不可用"})
                if token_user is None:
                    return JSONResponse(status_code=401, content={"detail": "无效的 API 令牌"})
                return await call_next(request)
            return JSONResponse(status_code=401, content={"detail": "未登录"})
        if not getattr(db_mod.AsyncSessionLocal, "is_ready", False):
            return JSONResponse(status_code=503, content={"detail": "数据库未配置"})
        from app.auth import _get_validated_session
        async with db_mod.AsyncSessionLocal() as db:
            try:
                session = await _get_validated_session(db, request)
                if not session:
                    return JSONResponse(status_code=401, content={"detail": "会话已过期"})
                result = await db.execute(
                    select(db_models.User).where(db_models.User.id == session.user_id)
                )
                user = result.scalar_one_or_none()
                if not user or user.status == "disabled":
                    return JSONResponse(status_code=401, content={"detail": "账号已禁用"})
            except SQLAlchemyError:
                logger.exception("Database error in auth_middleware — denying request")
                return JSONResponse(status_code=503, content={"detail": "服务暂时不可用"})
    return await call_next(request)


PASSWORD_CHANGE_WHITELIST = {
    "/api/auth/login",
    "/api/auth/login-form",
    "/api/auth/logout",
    "/api/auth/me",
    "/api/auth/change-password",
}


@app.middleware("http")
async def enforce_password_changed(request: Request, call_next):
    if request.method == "OPTIONS":
        return await call_next(request)
    path = request.url.path
    if not path.startswith("/api/"):
        return await call_next(request)
    if path in PASSWORD_CHANGE_WHITELIST or path in SETUP_PATHS:
        return await call_next(request)
    if any(path.startswith(skip) for skip in WS_AUTH_SKIP_PREFIXES):
        return await call_next(request)
    session_id = request.cookies.get("session_id")
    if not session_id:
        return await call_next(request)
    if not getattr(db_mod.AsyncSessionLocal, "is_ready", False):
        return await call_next(request)
    from app.auth import _get_validated_session
    async with db_mod.AsyncSessionLocal() as db:
        try:
            session = await _get_validated_session(db, request)
            if not session:
                return await call_next(request)
            result = await db.execute(
                select(db_models.User).where(db_models.User.id == session.user_id)
            )
            user = result.scalar_one_or_none()
            if user and user.must_change_password:
                return JSONResponse(status_code=403, content={"detail": "请先修改默认密码"})
        except SQLAlchemyError:
            logger.exception("Database error in enforce_password_changed — allowing request to proceed with caution")
            pass
    return await call_next(request)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    rid = request.headers.get("X-Request-ID") or request.cookies.get("request_id") or uuid.uuid4().hex[:12]
    set_request_id(rid)
    response: Response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    return response


_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.makedirs(os.path.join(_root, "reports"), exist_ok=True)
os.makedirs(os.path.join(_root, "logs"), exist_ok=True)

app.mount("/static", StaticFiles(directory="app/static"), name="static")

_assets_dir = os.path.join(_root, "app", "static", "assets")
if os.path.isdir(_assets_dir):
    app.mount("/assets", StaticFiles(directory=_assets_dir), name="assets")

app.mount("/reports", StaticFiles(directory="reports"), name="reports")

templates = Jinja2Templates(directory="app/templates")

app.include_router(project_router.router)
app.include_router(metrics_router.router)
app.include_router(testcase_router.router)
app.include_router(module_router.router)
app.include_router(suite_router.router)
app.include_router(report_router.router)
app.include_router(auth_router.router)
app.include_router(user_router.router)
app.include_router(config_router.router)
app.include_router(environment_router.router)
app.include_router(scheduler_router.router)
app.include_router(mgmt_agent_router.router)
app.include_router(audit_router.router)
app.include_router(gen_router.router)
app.include_router(recordings_router.router)
app.include_router(notification_router.router)
app.include_router(setup_router.router)
app.include_router(agent_definition_router.router)
app.include_router(agent_run_router.router)
app.include_router(api_test_router.router)
app.include_router(job_router.router)
app.include_router(chat_router.router)
app.include_router(quality_router.router)
app.include_router(plan_router.router)
app.include_router(element_router.router)
app.include_router(debug_router.router)
app.include_router(harness_router.router)
app.include_router(agent_harness_router.router)
app.include_router(webhook_router.router)
app.include_router(visual_router.router)
app.include_router(search_router.router)
app.include_router(ui_page_router.router)
app.include_router(impact_router.router)
app.include_router(data_pool_router.router)
app.include_router(virtual_service_router.router)
from app.routers.storage_state_router import router as storage_state_router  # noqa: E402
app.include_router(storage_state_router)
app.include_router(comment_router.router)
app.include_router(case_review_router.router)
from app.routers.api_test.mocks import public_router as api_mock_public_router
app.include_router(api_mock_public_router)

if AGENT_SUPPORT:
    app.include_router(agent_router)

app.websocket("/ws/logs/{run_id}")(websocket_logs)


async def _agent_run_websocket(websocket: WebSocket, run_id: int):
    """Agent 运行实时观察 WebSocket 端点。

    与 /ws/logs/{run_id} 模式一致：
    - 客户端连接后持续接收 agent_run 的状态推送
    - 支持 ping/pong 心跳保持连接
    """
    await agent_run_ws.connect(websocket, run_id)
    try:
        while True:
            data = await websocket.receive_text()
            try:
                msg = _json.loads(data)
                if msg.get("type") == "ping":
                    await websocket.send_text(_json.dumps({"type": "pong"}))
            except _json.JSONDecodeError:
                pass
    except WebSocketDisconnect:
        await agent_run_ws.disconnect(websocket, run_id)
    except (RuntimeError, ConnectionError) as exc:
        logger.warning("Agent run WebSocket 错误 (run_id=%s): %s", run_id, exc)
        await agent_run_ws.disconnect(websocket, run_id)


app.websocket("/ws/agent-runs/{run_id}")(_agent_run_websocket)

# 034 对话工作台实时通道（仅推送；cookie 鉴权 + 会话所有权校验）
from app.routers.chat.ws import chat_conversation_ws  # noqa: E402

app.websocket("/ws/conversations/{conversation_id}")(chat_conversation_ws)

# 035 US4：MCP 服务端出口（外部智能体接入；Bearer vt_ 鉴权，stateless streamable HTTP）
from app.routers.mcp import register_mcp_routes  # noqa: E402

register_mcp_routes(app)


_SPA_INDEX = os.path.join(_root, "app", "static", "index.html")


def _serve_spa():
    if os.path.isfile(_SPA_INDEX):
        with open(_SPA_INDEX, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(content="<h1>Frontend not built</h1>", status_code=503)


@app.get("/", response_class=HTMLResponse)
async def read_root(request: Request):
    return _serve_spa()


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return _serve_spa()


@app.get("/health")
async def health_check():
    """增强型健康检查 — 包含 DB + BrowserPool 探活。"""
    db_status = "ok"
    browser_status = "unknown"
    if db_mod.AsyncSessionLocal is not None:
        try:
            from sqlalchemy import text
            async with db_mod.AsyncSessionLocal() as _hc_db:
                await _hc_db.execute(text("SELECT 1"))
        except Exception as e:
            db_status = f"error: {e}"
    else:
        db_status = "not configured"

    try:
        from core.browser_pool import BrowserPool
        async with BrowserPool._lock:
            active = len(BrowserPool._instances)
        browser_status = f"{active} active"
    except Exception as e:
        browser_status = f"error: {e}"

    return {
        "status": "ok" if db_status == "ok" else "degraded",
        "database": db_status,
        "browser_pool": browser_status,
    }


@app.get("/{path:path}", response_class=HTMLResponse)
async def catch_all(request: Request, path: str):
    if path.startswith("api/") or path.startswith("static/") or path.startswith("assets/") or path.startswith("reports/"):
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
    return _serve_spa()


def start():
    logger.info("在 http://%s:%s 启动服务器", APP_HOST, APP_PORT)
    uvicorn.run(
        "app.main:app",
        host=APP_HOST,
        port=APP_PORT,
        reload=True,
        reload_dirs=["app", "core", "agent"],
        reload_excludes=[
            "*.db", "*.db-wal", "*.db-shm",
            "reports/*", "logs/*",
            "*.pyc", "__pycache__/*",
            "frontend/*", "node_modules/*",
        ],
    )


if __name__ == "__main__":
    start()
