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
from core.log_setup import setup_logging, set_request_id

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
from .routers import agent_harness_router, harness_native_router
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
        # 094：启动字段迁移拆分至 app/bootstrap/ddl.py，main.py 只保留启动编排
        from app.bootstrap.ddl import apply_startup_ddl

        await apply_startup_ddl(engine)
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
        # 097：收敛中断的协作团队/子会话，并补齐缺失的团队报告
        from core.agent_harness.team import recover_team_sessions

        _teams = await recover_team_sessions()
        if _teams:
            logger.info("Harness 协作任务启动恢复: %s", _teams)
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
                    from app.services.batch_finalize import finalize_batch

                    await finalize_batch(int(batch_id), None, max_wait_seconds=1)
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
PUBLIC_PREFIXES = ("/api/integrations/gitlab/", "/api/harness/share/")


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

# 095：桌面客户端可注入打包后的前端 dist 目录；默认仍用仓库内 app/static
_static_dir = os.environ.get("VOYANTEST_STATIC_DIR") or os.path.join(_root, "app", "static")
if not os.path.isabs(_static_dir):
    _static_dir = os.path.join(_root, _static_dir)

app.mount("/static", StaticFiles(directory=_static_dir), name="static")

_assets_dir = os.path.join(_static_dir, "assets")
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
app.include_router(harness_native_router.router)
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


_SPA_INDEX = os.path.join(_static_dir, "index.html")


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
