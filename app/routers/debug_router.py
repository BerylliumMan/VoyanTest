"""080 调试器：创建会话、命令控制、WebSocket 事件流。"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import get_current_user, get_user_project_filter
from app.database import get_async_db
from app.models.project import Environment
from app.models.testcase import TestCase, TestStep
from app.models.auth import User
from core.debug_session import get_session, new_session

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["debugger"])

_STEP_FIELDS = ("id", "step_order", "description", "expected_result", "structured_step", "action", "target_name", "selector")


class DebugSessionIn(BaseModel):
    case_id: int
    environment_id: Optional[int] = None
    headless: Optional[bool] = None
    breakpoints: list[int] = Field(default_factory=list)


class DebugCommandIn(BaseModel):
    cmd: str
    step_order: Optional[int] = None
    enabled: Optional[bool] = True


async def _load_case(db: AsyncSession, user: User, case_id: int) -> TestCase:
    case = (await db.execute(
        select(TestCase).where(TestCase.id == case_id).options(selectinload(TestCase.steps))
    )).scalar_one_or_none()
    if case is None:
        raise HTTPException(404, "用例不存在")
    allowed = get_user_project_filter(user)
    if allowed is not None and case.project_id not in allowed:
        raise HTTPException(404, "用例不存在")
    return case


async def _load_environment(db: AsyncSession, project_id: int, environment_id: Optional[int]) -> Optional[Environment]:
    if environment_id:
        env = await db.get(Environment, environment_id)
        if env is None or env.project_id != project_id:
            raise HTTPException(404, "环境不存在")
        return env
    stmt = select(Environment).where(Environment.project_id == project_id)
    rows = (await db.execute(stmt.order_by(Environment.is_default.desc(), Environment.id))).scalars().all()
    return rows[0] if rows else None


def _session_payload(sess) -> dict:
    return {
        "session_id": sess.id, "case_id": sess.case_id, "case_name": sess.case_name,
        "state": sess.state, "base_url": sess.base_url, "browser": sess.browser,
        "steps": sess.steps, "current_order": sess.current_order,
        "breakpoints": sorted(sess.breakpoints), "token": sess.token,
    }


@router.post("/debug/sessions")
async def create_debug_session(
    payload: DebugSessionIn,
    db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    case = await _load_case(db, user, payload.case_id)
    env = await _load_environment(db, case.project_id, payload.environment_id)
    steps = []
    for idx, step in enumerate(sorted(case.steps, key=lambda s: s.step_order or 0), start=1):
        structured = step.structured_step or {}
        if isinstance(structured, str):
            try:
                structured = json.loads(structured)
            except Exception:
                structured = {}
        steps.append({
            "order": idx,
            "step_id": step.id,
            "description": step.description or structured.get("action") or "",
            "expected_result": step.parsed_result or "",
            "structured_step": structured,
            "action": structured.get("action"),
            "target_name": structured.get("target_name"),
            "selector": structured.get("selector"),
            "done": False,
        })
    if not steps:
        raise HTTPException(400, "用例没有可调试的步骤")
    sess = new_session(
        case_id=case.id, case_name=case.name, project_id=case.project_id,
        user_id=user.id, steps=steps,
        base_url=(env.base_url if env else ""), browser=(env.browser if env else "chromium") or "chromium",
        headless=(payload.headless if payload.headless is not None else (env.headless if env else True)),
        cookies=(env.cookies if env else []) or [],
        breakpoints=set(int(x) for x in payload.breakpoints if int(x) > 0),
    )
    sess.task = asyncio.create_task(sess.run())
    return _session_payload(sess)


@router.get("/debug/sessions/{session_id}")
async def get_debug_session(session_id: str, user: User = Depends(get_current_user)):
    sess = get_session(session_id)
    if sess is None or sess.user_id != user.id:
        raise HTTPException(404, "调试会话不存在")
    return _session_payload(sess)


@router.post("/debug/sessions/{session_id}/command")
async def debug_command(session_id: str, payload: DebugCommandIn, user: User = Depends(get_current_user)):
    sess = get_session(session_id)
    if sess is None or sess.user_id != user.id:
        raise HTTPException(404, "调试会话不存在")
    if payload.cmd not in {"pause", "resume", "continue", "next", "until", "retry", "stop", "breakpoint"}:
        raise HTTPException(422, f"未知命令: {payload.cmd}")
    kwargs = {}
    if payload.cmd in {"until", "breakpoint"}:
        if not payload.step_order or payload.step_order <= 0:
            raise HTTPException(422, "step_order 必须为正整数")
        kwargs["step_order"] = payload.step_order
        if payload.cmd == "breakpoint":
            kwargs["enabled"] = bool(payload.enabled)
    await sess.submit(payload.cmd, **kwargs)
    return {"ok": True, "state": sess.state, "current_order": sess.current_order}


@router.delete("/debug/sessions/{session_id}")
async def stop_debug_session(session_id: str, user: User = Depends(get_current_user)):
    sess = get_session(session_id)
    if sess is None or sess.user_id != user.id:
        raise HTTPException(404, "调试会话不存在")
    await sess.submit("stop")
    return {"ok": True}


async def _ws_user(websocket: WebSocket, token: str | None):
    from app.auth import get_session as get_login_session
    from app.database import AsyncSessionLocal
    sid = token or websocket.cookies.get("session_id")
    if not sid:
        return None
    async with AsyncSessionLocal() as db:
        row = await get_login_session(db, sid)
        if row is None:
            return None
        return await db.get(User, row.user_id)


@router.websocket("/debug/ws/{session_id}")
async def debug_ws(websocket: WebSocket, session_id: str, token: str | None = Query(default=None)):
    user = await _ws_user(websocket, token)
    if user is None:
        await websocket.close(code=4001, reason="unauthorized")
        return
    sess = get_session(session_id)
    if sess is None or sess.user_id != user.id:
        await websocket.close(code=4004, reason="session not found")
        return
    await websocket.accept()
    try:
        await websocket.send_json({"type": "snapshot", **_session_payload(sess)})

        async def sender():
            while True:
                ev = await sess.events.get()
                await websocket.send_json(ev)
                if ev.get("type") == "done":
                    return

        async def receiver():
            while True:
                try:
                    raw = await websocket.receive_text()
                except WebSocketDisconnect:
                    return
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                cmd = str(data.get("cmd") or data.get("type") or "")
                if cmd in {"ping"}:
                    await websocket.send_json({"type": "pong"})
                    continue
                if cmd in {"pause", "resume", "continue", "next", "until", "retry", "stop", "breakpoint"}:
                    kwargs = {}
                    if data.get("step_order"):
                        kwargs["step_order"] = int(data["step_order"])
                    if cmd == "breakpoint":
                        kwargs["enabled"] = bool(data.get("enabled", True))
                    await sess.submit(cmd, **kwargs)

        send_task = asyncio.create_task(sender())
        recv_task = asyncio.create_task(receiver())
        done, pending = await asyncio.wait({send_task, recv_task}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            exc = task.exception()
            if exc:
                logger.debug("debug ws task ended: %s", exc)
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("debug ws error session=%s", session_id)
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
