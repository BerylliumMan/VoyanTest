"""Agent router — HTTP API for agent listing + WebSocket for agent communication."""

import json
import logging
from typing import List

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from .models import AgentInfo, AgentRegistration, WSMessage, WSMessageType
from .manager import agent_manager
from app.tz import now as tz_now

logger = logging.getLogger(__name__)
run_log_logger = logging.getLogger("agent.run_log")

router = APIRouter(prefix="/api/agents", tags=["Agents"])


def _log_agent_run_log(agent_id: str, run_id: str | None, payload: dict) -> None:
    """Forward Agent RUN_LOG to server logs (does not resolve pending requests)."""
    level = str((payload or {}).get("level") or "info").lower()
    message = str((payload or {}).get("message") or "").strip()
    if not message:
        return
    step = (payload or {}).get("step_order")
    backend = (payload or {}).get("backend") or ""
    prefix = f"[agent={agent_id} run={run_id or '-'}]"
    if step is not None and step != "":
        prefix += f" [step={step}]"
    if backend:
        prefix += f" [{backend}]"
    line = f"{prefix} {message}"
    log_fn = getattr(run_log_logger, level, None)
    if not callable(log_fn):
        log_fn = run_log_logger.info
    log_fn(line)


# ---- HTTP: Agent listing ----

@router.get("/", response_model=List[AgentInfo])
async def list_agents():
    return await agent_manager.get_online_agents()


# ---- WebSocket: Agent communication ----

async def _handle_client_control(action: str, batch_id, user=None) -> tuple[bool, str]:
    """077：客户端界面的暂停/停止请求，写入跨进程控制表。"""
    from app.database import AsyncSessionLocal
    from app import execution_control, db_models
    from app.crud import run as crud_run
    from app.services import control_store
    from app.tz import now as tz_now

    try:
        bid = int(batch_id or 0)
    except (TypeError, ValueError):
        return False, "缺少 batch_id"
    if bid <= 0:
        return False, "缺少 batch_id"
    try:
        async with AsyncSessionLocal() as db:
            batch = await db.get(db_models.RunBatch, bid)
            if batch is None:
                return False, "批次不存在"
            # 安全：只允许批次所属项目内、且为触发者本人的登录用户控制（管理员例外）
            from app.auth import get_user_project_filter

            if user is not None and getattr(user, "role", None) != "admin":
                allowed_ids = get_user_project_filter(user)
                if allowed_ids is not None and batch.project_id not in allowed_ids:
                    return False, "无权控制该项目批次"
                if batch.triggered_by and batch.triggered_by != getattr(user, "username", ""):
                    return False, "无权控制他人发起的批次"
            if action == "pause":
                if batch.status != "running":
                    return False, f"当前批次状态为 {batch.status}，无法暂停"
                await control_store.request_pause(db, bid)
                try:
                    await execution_control.request_pause(bid)
                except Exception:
                    pass
                batch.status = "paused"
                await db.commit()
                return True, "已请求暂停（当前用例结束后生效）"
            if action == "resume":
                if batch.status != "paused":
                    return False, f"当前批次状态为 {batch.status}，无需继续"
                await control_store.clear_pause(db, bid)
                try:
                    await execution_control.request_resume(bid)
                except Exception:
                    pass
                batch.status = "running"
                await db.commit()
                return True, "已继续执行"
            if action == "stop":
                if batch.status not in ("running", "paused"):
                    return False, f"当前批次状态为 {batch.status}，无法停止"
                await control_store.request_stop(db, bid)
                try:
                    await execution_control.request_stop(bid)
                except Exception:
                    pass
                await crud_run.cancel_remaining_batch_runs(
                    db, bid, message="客户端界面停止执行", include_running=True,
                )
                batch.status = "cancelled"
                batch.finished_at = tz_now()
                await db.commit()
                return True, "已停止批次"
            return False, f"未知操作: {action}"
    except Exception as exc:  # noqa: BLE001
        logger.warning("客户端控制请求失败: %s", exc, exc_info=True)
        return False, f"控制请求失败: {exc}"


@router.websocket("/ws/{agent_name}")
async def agent_websocket(ws: WebSocket, agent_name: str):
    """WebSocket endpoint for agent clients. Each agent connects here with its name."""

    # Auth: require valid session_id cookie (mirrors app/websocket.py:89-106)
    # Support both Cookie header and ?token= query param
    from app.auth import (
        _parse_session_cookie,
        _verify_session,
        authenticate_api_token_full,
    )
    from app import db_models
    from sqlalchemy import select as _sa_select

    raw_cookie = ws.cookies.get("session_id") or ""
    cookie_sid, cookie_sig = _parse_session_cookie(raw_cookie) if raw_cookie else (None, None)
    query_token = ws.query_params.get("token") or ""
    if not cookie_sid and not query_token:
        await ws.close(code=4001, reason="missing session_id")
        return
    from app.database import AsyncSessionLocal
    from app.auth import get_session
    _session_user = None
    async with AsyncSessionLocal() as _auth_db:
        _session = None
        if cookie_sid:
            # 093：只接受带签名的会话 cookie；裸 session_id 不认（防泄露后被冒用连 Agent WS）
            if not cookie_sig:
                await ws.close(code=4003, reason="invalid session")
                return
            _session = await get_session(_auth_db, cookie_sid)
            if _session and not _verify_session(cookie_sid, _session.user_id, cookie_sig):
                _session = None
        elif str(query_token).startswith("vt_"):
            token_user, _token = await authenticate_api_token_full(
                _auth_db, f"Bearer {query_token}"
            )
            _session = None
            _session_user = token_user
        else:
            # ?token= 必须携带签名（sid.sig）或 vt_ 令牌，否则视为非法
            q_sid, q_sig = _parse_session_cookie(query_token)
            if not q_sid or not q_sig:
                await ws.close(code=4003, reason="invalid session")
                return
            _session = await get_session(_auth_db, q_sid)
            if _session and not _verify_session(q_sid, _session.user_id, q_sig):
                _session = None
        if not _session:
            if _session_user is None:
                await ws.close(code=4003, reason="invalid session")
                return
        else:
            _session_user = (
                await _auth_db.execute(
                    _sa_select(db_models.User).where(db_models.User.id == _session.user_id)
                )
            ).scalar_one_or_none()
            if _session_user is None or _session_user.status == "disabled":
                await ws.close(code=4003, reason="invalid session")
                return

    await ws.accept()
    agent_id = agent_name
    session = None

    # 服务端观测的连接来源 IP（用于「当前 PC 的客户端」匹配；反代下按 X-Forwarded-For）
    _fwd = (ws.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    observed_ip = _fwd or (ws.client.host if ws.client else "")

    async def _send(raw: str):
        # Avoid Starlette ASGI crash when client already disconnected
        try:
            from starlette.websockets import WebSocketState
            if getattr(ws, "client_state", None) != WebSocketState.CONNECTED:
                raise ConnectionError(
                    f"Agent WebSocket already closed (state={getattr(ws, 'client_state', None)})"
                )
        except ImportError:
            pass
        try:
            await ws.send_text(raw)
        except RuntimeError as exc:
            # e.g. Unexpected ASGI message 'websocket.send' after websocket.close
            raise ConnectionError(f"Agent WebSocket send failed: {exc}") from exc

    async def _sync_to_db(name: str, ip: str, hostname: str):
        """Create or update AgentDB record for this WebSocket agent."""
        try:
            from app.database import AsyncSessionLocal
            from app.db_models import Agent as AgentDBModel
            from sqlalchemy import select
            async with AsyncSessionLocal() as db:
                result = await db.execute(select(AgentDBModel).where(AgentDBModel.name == name))
                existing = result.scalar_one_or_none()
                if existing:
                    existing.status = "online"
                    existing.last_heartbeat = tz_now()
                else:
                    agent = AgentDBModel(
                        name=name,
                        endpoint=f"ws://{ip}" if ip else "",
                        description=f"WebSocket Agent ({hostname})",
                        status="online",
                    )
                    db.add(agent)
                await db.commit()
        except Exception as exc:
            logger.warning(f"Failed to sync agent to DB: {exc}")

    try:
        while True:
            raw = await ws.receive_text()
            msg = WSMessage(**json.loads(raw))

            if msg.type == WSMessageType.REGISTERED:
                reg = AgentRegistration(**msg.payload)
                agent_id = agent_name
                try:
                    agent = await agent_manager.register(
                        agent_id,
                        reg,
                        _send,
                        owner_user_id=getattr(_session_user, "id", None),
                    )
                except PermissionError as exc:
                    await ws.close(code=4403, reason=str(exc))
                    session = None
                    return
                session = await agent_manager.get_session(agent_id)
                if session is not None and observed_ip:
                    session.agent.observed_ip = observed_ip
                await _sync_to_db(agent_name, reg.ip_address, reg.hostname)
                ack = WSMessage(type=WSMessageType.REGISTERED, agent_id=agent_id,
                                payload={"status": "ok", "message": f"Registered as {agent_id}"})
                await session.send(ack) if session else None

            elif msg.type == WSMessageType.HEARTBEAT:
                await agent_manager.heartbeat(agent_id)
                await _sync_to_db(agent_name, "", "")

            elif msg.type == WSMessageType.RUN_LOG:
                # Fire-and-forget progress logs — do NOT session.resolve / resolve_pending
                _log_agent_run_log(agent_id, msg.run_id, msg.payload or {})

            elif msg.type in (WSMessageType.STEP_RESULT, WSMessageType.SNAPSHOT_RESULT,
                              WSMessageType.SCREENSHOT_RESULT, WSMessageType.LIVE_INPUT_RESULT,
                              WSMessageType.RUN_COMPLETE,
                              WSMessageType.COMPILED_SCRIPT_RESULT,
                              WSMessageType.RECORDING_READY, WSMessageType.RECORDING_EVENTS,
                              WSMessageType.API_RESPONSE):
                if session:
                    session.resolve(msg)
                    if msg.run_id:
                        agent_manager.resolve_pending(msg.run_id, msg.payload or {})

            elif msg.type == WSMessageType.CLIENT_CONTROL:
                # 077：客户端界面暂停/停止当前批次
                ctl = msg.payload or {}
                action = str(ctl.get("action") or "")
                batch_id = ctl.get("batch_id")
                ok, detail = await _handle_client_control(action, batch_id, _session_user)
                try:
                    await agent_manager.send(agent_name, {
                        "type": WSMessageType.CLIENT_CONTROL_RESULT.value,
                        "run_id": msg.run_id,
                        "action": action,
                        "batch_id": batch_id,
                        "success": ok,
                        "detail": detail,
                    })
                except Exception:
                    logger.debug("回传 client_control_result 失败", exc_info=True)

            elif msg.type == WSMessageType.ERROR:
                logger.error(f"Agent {agent_id} error: {msg.payload.get('message')}")
                if session:
                    session.resolve(msg)
                    if msg.run_id:
                        agent_manager.resolve_pending(msg.run_id, msg.payload or {})

    except WebSocketDisconnect:
        logger.info(f"Agent {agent_id} disconnected")
    except Exception as e:
        logger.error(f"Agent {agent_id} error: {e}")
    finally:
        await agent_manager.unregister(agent_id, session)
