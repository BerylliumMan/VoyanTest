"""092 Agent Harness 会话执行入口（Runtime 实现 + 后台任务）。"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
from typing import Any

from app.tz import now as tz_now

logger = logging.getLogger(__name__)

_TASKS: set[asyncio.Task] = set()


def worker_id() -> str:
    return os.environ.get("AGENT_WORKER_ID") or f"{socket.gethostname()}:{os.getpid()}"


class SessionRuntime:
    """把 AgentLoop 的事件/状态/审批/steering 绑定到数据库。"""

    def __init__(self, session_id: str):
        self.session_id = session_id
        self._last_msg_id = 0

    async def _db(self):
        from app.database import AsyncSessionLocal

        return AsyncSessionLocal()

    async def emit(self, type_: str, payload: dict | None = None, summary: str | None = None) -> int:
        from app.services.agent_harness import append_event

        async with await self._db() as db:
            return await append_event(db, self.session_id, type_, payload or {}, summary)

    async def get_status(self) -> str:
        from app.db_models import AgentSession

        async with await self._db() as db:
            row = await db.get(AgentSession, self.session_id)
            return row.status if row else "failed"

    async def set_status(self, status: str) -> None:
        from app.services.agent_harness import update_status

        async with await self._db() as db:
            await update_status(db, self.session_id, status)

    async def heartbeat(self) -> None:
        from app.db_models import AgentSession

        async with await self._db() as db:
            row = await db.get(AgentSession, self.session_id)
            if row:
                row.heartbeat_at = tz_now()
                await db.commit()

    async def take_steering(self) -> list[str]:
        from sqlalchemy import select

        from app.db_models import HarnessMessage

        async with await self._db() as db:
            rows = (
                await db.execute(
                    select(HarnessMessage)
                    .where(
                        HarnessMessage.session_id == self.session_id,
                        HarnessMessage.role == "user",
                        HarnessMessage.consumed_seq == 0,
                        HarnessMessage.id > self._last_msg_id,
                    )
                    .order_by(HarnessMessage.id.asc())
                    .limit(10)
                )
            ).scalars().all()
            for row in rows:
                self._last_msg_id = max(self._last_msg_id, row.id)
                row.consumed_seq = 1
            if rows:
                await db.commit()
            return [row.content for row in rows]

    async def create_approval(self, tool_name: str, arguments: dict, event_seq: int) -> dict:
        from app.services.agent_harness import create_approval

        async with await self._db() as db:
            return await create_approval(
                db, self.session_id, event_seq=event_seq, tool_name=tool_name, arguments=arguments
            )

    async def wait_approval(self, approval_id: int, timeout_s: float) -> str:
        from core.agent_harness.approval import request_agent_approval

        return await request_agent_approval(
            self.session_id,
            approval_id,
            tool_name="",
            arguments={},
            timeout_s=timeout_s,
        )

    async def record_artifact(self, kind: str, name: str, path: str | None = None, meta: dict | None = None) -> None:
        from app.services.agent_harness import add_artifact

        async with await self._db() as db:
            await add_artifact(db, self.session_id, kind=kind, name=name, path=path, meta=meta or {})


async def _load_session(session_id: str):
    from app.db_models import AgentProfile, AgentSession, Project, User

    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        row = await db.get(AgentSession, session_id)
        if row is None:
            return None
        profile = await db.get(AgentProfile, row.profile_id) if row.profile_id else None
        project = await db.get(Project, row.project_id) if row.project_id else None
        user = await db.get(User, row.created_by) if row.created_by else None
        return {
            "session": row,
            "profile": profile,
            "project": project,
            "user": user,
            "snapshot": {
                "id": row.id,
                "project_id": row.project_id,
                "created_by": row.created_by,
                "goal": row.goal,
                "profile_id": row.profile_id,
            },
        }


async def execute_session(session_id: str, *, mcp_factory=None, gateway=None, toolbus_factory=None) -> None:
    import contextlib

    from core.agent_harness.context import ContextBuilder
    from core.agent_harness.loop import AgentLoop
    from core.agent_harness.policy import evaluate_policy
    from core.agent_harness.tools import ToolBus, tools_for_profile

    loaded = await _load_session(session_id)
    if loaded is None:
        logger.warning("Agent 会话不存在: %s", session_id)
        return
    session = loaded["session"]
    profile = loaded["profile"]
    project = loaded["project"]
    user = loaded["user"]
    if profile is None:
        logger.warning("Agent 会话 %s 缺少 Profile", session_id)
        return

    runtime = SessionRuntime(session_id)
    from app.services.agent_harness import update_status

    from app.database import AsyncSessionLocal

    # 093：只有 queued/interrupted 能启动；重复 spawn 或已停止会话直接跳过，避免双 loop 覆盖停止态
    async with AsyncSessionLocal() as db:
        from app.services.agent_harness import transition_status

        claimed = await transition_status(db, session_id, ("queued", "interrupted"), "running")
    if not claimed:
        logger.info("Agent 会话 %s 非 queued/interrupted，跳过启动", session_id)
        return

    mcp = None
    try:
        await runtime.emit("profile_selected", {"profile": profile.name, "project_id": session.project_id})
        if mcp_factory is not None:
            mcp = mcp_factory()
        else:
            from core.playwright_manager import PlaywrightMCPManager

            mcp = PlaywrightMCPManager(
                browser_type=(getattr(project, "browser", None) or "chromium"),
                headless=bool(getattr(project, "headless", True)),
            )
        await runtime.emit("browser_starting", {"browser": getattr(mcp, "browser_type", "chromium")})
        await mcp.start()
        await runtime.emit("browser_ready", {})

        if gateway is None:
            from core.agent_harness.llm import ModelGateway

            gateway = ModelGateway()
        if toolbus_factory is not None:
            toolbus = toolbus_factory(mcp)
        else:
            toolbus = ToolBus(
                mcp,
                session_id=session_id,
                project_id=session.project_id,
                user_id=session.created_by,
            )
        tools = tools_for_profile(profile)
        project_info = {"id": session.project_id, "name": getattr(project, "name", "")}
        context = ContextBuilder(profile=profile, goal=session.goal, project=project_info, tools=tools)
        context.add_step("系统", f"浏览器已就绪，项目 base_url={getattr(project, 'base_url', '') or '未配置'}")
        loop = AgentLoop(
            runtime=runtime,
            gateway=gateway,
            toolbus=toolbus,
            context=context,
            tools=tools,
            policy=lambda _loop, name: evaluate_policy(profile, name),
            max_turns=getattr(profile, "max_turns", 20),
            max_tool_calls=getattr(profile, "max_tool_calls", 60),
            timeout_s=getattr(profile, "timeout_s", 900),
        )
        result = await loop.run()

        final_status = result.status
        if final_status in ("cancelled", "stopped"):
            final_status = "cancelled"
        async with AsyncSessionLocal() as db:
            # 093：条件迁移，用户已停止/取消时不被终态覆盖
            from app.services.agent_harness import transition_status

            await transition_status(
                db, session_id, ("running", "paused", "waiting_approval", "stopping"),
                final_status, error=result.error,
            )
            from app.db_models import AgentSession

            row = await db.get(AgentSession, session_id)
            if row is not None:
                row.turns_used = result.turns
                row.tool_calls_used = result.tool_calls
                row.model = getattr(gateway, "model", None)
                await db.commit()
        await runtime.emit(
            "session_finished",
            {
                "status": final_status,
                "summary": result.summary[:2000],
                "turns": result.turns,
                "tool_calls": result.tool_calls,
                "usage": result.usage,
                "error": result.error,
            },
            summary=(result.summary or final_status)[:500],
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Agent 会话执行失败 session=%s", session_id)
        try:
            async with AsyncSessionLocal() as db:
                from app.services.agent_harness import transition_status

                await transition_status(
                    db, session_id, ("running", "paused", "waiting_approval", "stopping"),
                    "failed", error=str(exc)[:4000],
                )
            await runtime.emit("error", {"error": str(exc)[:2000]}, summary=f"会话失败：{exc}"[:500])
            await runtime.emit("session_finished", {"status": "failed", "error": str(exc)[:2000]})
        except Exception:  # noqa: BLE001
            logger.exception("写入 Agent 失败事件失败 session=%s", session_id)
    finally:
        if mcp is not None:
            with contextlib.suppress(Exception):
                await mcp.stop()


def spawn_session(session_id: str) -> asyncio.Task:
    """在当前事件循环启动会话后台任务。"""
    task = asyncio.create_task(execute_session(session_id))

    def _done(t: asyncio.Task) -> None:
        _TASKS.discard(t)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.error("Agent 后台任务失败 session=%s", session_id, exc_info=(type(exc), exc, exc.__traceback__))

    _TASKS.add(task)
    task.add_done_callback(_done)
    return task


async def recover_agent_sessions() -> int:
    """启动时把非终态会话标记 interrupted。"""
    from app.database import AsyncSessionLocal
    from app.services.agent_harness import recover_orphan_sessions

    async with AsyncSessionLocal() as db:
        return await recover_orphan_sessions(db)
