"""092 Agent Harness 服务层：会话、消息、事件、审批、Profile、恢复。"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, or_, select, update

from app.services.access import (
    ensure_project_access_optional as ensure_project_access,
    require_project_admin,
)
from app.tz import now as tz_now

logger = logging.getLogger(__name__)

SESSION_STATUSES = {
    "queued", "running", "paused", "waiting_approval", "stopping",
    "completed", "failed", "cancelled", "interrupted",
}
TERMINAL_STATUSES = {"completed", "failed", "cancelled", "interrupted"}
ACTIVE_STATUSES = {"queued", "running", "paused", "waiting_approval"}

# 098：Harness 全域化 —— 页面入口域与 context 白名单（≤8KB）
HARNESS_SURFACES = ("tasks", "assets", "execution", "reports", "settings")
CONTEXT_MAX_BYTES = 8192
CONTEXT_ALLOWED_KEYS = {
    "surface", "project_id", "tab", "filters", "selected_ids", "batch_id",
    "case_id", "run_id", "team_id", "entity_type", "entity_id", "action", "cmd",
}


def _validate_context(context: Any) -> dict | None:
    if context is None:
        return None
    if not isinstance(context, dict):
        raise HTTPException(status_code=422, detail="context 必须是对象")
    unknown = set(context) - CONTEXT_ALLOWED_KEYS
    if unknown:
        raise HTTPException(status_code=422, detail=f"context 含不允许的字段: {sorted(unknown)}")
    try:
        raw = json.dumps(context, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="context 必须可序列化为 JSON")
    if len(raw) > CONTEXT_MAX_BYTES:
        raise HTTPException(status_code=422, detail=f"context 超过 {CONTEXT_MAX_BYTES} 字节")
    return json.loads(raw.decode("utf-8"))


def _is_untouched_builtin(row) -> bool:
    """内置 Profile 从未被用户改过：created_at 与 updated_at 基本一致（容差 1s）。"""
    if row.created_at is None or row.updated_at is None:
        return True
    try:
        return abs((row.updated_at - row.created_at).total_seconds()) < 1.0
    except TypeError:
        return False


def _access_denied() -> HTTPException:
    return HTTPException(status_code=403, detail="无权访问该项目")




def _project_ids_for(user) -> list[int] | None:
    if user.role == "admin":
        return None
    return user.project_ids or []


def _can_access_session(user, row) -> bool:
    """项目会话按项目权限；无项目会话只允许创建者本人（admin 不受限）。

    098：settings 域只允许 admin（即便会话绑定了项目，普通成员也不可读）。
    """
    if user is None:
        return True
    if (getattr(user, "role", "") or "") == "admin":
        return True
    if getattr(row, "surface", "tasks") == "settings":
        return False
    if row.created_by is not None and row.created_by == getattr(user, "id", None):
        return True
    if row.project_id is None:
        return False
    return row.project_id in (user.project_ids or [])


def _session_dict(row, *, profile_name: str | None = None, project_name: str | None = None) -> dict:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "project_name": project_name,
        "profile_id": row.profile_id,
        "profile_name": profile_name,
        "title": row.title,
        "goal": row.goal,
        "status": row.status,
        "model": row.model,
        "turns_used": row.turns_used,
        "tool_calls_used": row.tool_calls_used,
        "last_error": row.last_error,
        "owner_worker_id": row.owner_worker_id,
        "created_by": row.created_by,
        "surface": getattr(row, "surface", "tasks") or "tasks",
        "context": getattr(row, "context", None),
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def seed_builtin_profiles(db) -> list:
    """幂等写入内置 Profile；返回所有 profile 行。"""
    from app.db_models import AgentProfile
    from core.agent_harness.config import BUILTIN_PROFILES

    existing = {
        row.name: row
        for row in (await db.execute(select(AgentProfile))).scalars().all()
    }
    for spec in BUILTIN_PROFILES:
        row = existing.get(spec["name"])
        if row is None:
            row = AgentProfile(
                name=spec["name"],
                display_name=spec["display_name"],
                description=spec.get("description", ""),
                system_prompt=spec.get("system_prompt", ""),
                tool_allowlist=spec.get("tool_allowlist", []),
                approval_tools=spec.get("approval_tools", []),
                max_turns=spec.get("max_turns", 20),
                max_tool_calls=spec.get("max_tool_calls", 60),
                timeout_s=spec.get("timeout_s", 900),
                is_builtin=True,
            )
            db.add(row)
            existing[spec["name"]] = row
        elif row.is_builtin and _is_untouched_builtin(row):
            row.display_name = spec["display_name"]
            row.description = spec.get("description", "")
            row.system_prompt = spec.get("system_prompt", "")
            row.tool_allowlist = spec.get("tool_allowlist", [])
            row.approval_tools = spec.get("approval_tools", [])
            row.max_turns = spec.get("max_turns", 20)
            row.max_tool_calls = spec.get("max_tool_calls", 60)
            row.timeout_s = spec.get("timeout_s", 900)
    await db.commit()
    return list((await db.execute(select(AgentProfile).order_by(AgentProfile.id))).scalars().all())


def profile_dict(row) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "display_name": row.display_name,
        "description": row.description or "",
        "system_prompt": row.system_prompt or "",
        "tool_allowlist": row.tool_allowlist or [],
        "approval_tools": row.approval_tools or [],
        "max_turns": row.max_turns,
        "max_tool_calls": row.max_tool_calls,
        "timeout_s": row.timeout_s,
        "is_builtin": bool(row.is_builtin),
    }


async def list_profiles(db, user) -> list[dict]:
    from app.db_models import AgentProfile

    await seed_builtin_profiles(db)
    rows = (await db.execute(select(AgentProfile).order_by(AgentProfile.id))).scalars().all()
    return [profile_dict(r) for r in rows]


async def get_profile(db, profile_id: int | None = None, name: str | None = None):
    from app.db_models import AgentProfile

    if profile_id is not None:
        row = await db.get(AgentProfile, profile_id)
    elif name:
        row = (await db.execute(select(AgentProfile).where(AgentProfile.name == name))).scalar_one_or_none()
    else:
        row = (await db.execute(select(AgentProfile).order_by(AgentProfile.id))).scalars().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Agent Profile 不存在")
    return row


async def create_session(
    db,
    user,
    *,
    goal: str,
    project_id: int | None = None,
    profile_id: int | None = None,
    profile_name: str | None = None,
    title: str = "",
    surface: str = "tasks",
    context: dict | None = None,
) -> dict:
    from app.db_models import AgentProfile, AgentSession, Project

    goal = (goal or "").strip()
    if not goal:
        raise HTTPException(status_code=422, detail="goal 不能为空")
    if surface not in HARNESS_SURFACES:
        raise HTTPException(status_code=422, detail=f"不支持的 surface: {surface}")
    is_admin = getattr(user, "role", None) == "admin"
    if surface == "settings":
        # 设置域：仅 admin；project_id 可空；默认 profile = platform-admin
        await require_project_admin(user)
        if project_id is not None:
            project = await db.get(Project, project_id)
            if project is None:
                raise HTTPException(status_code=404, detail="项目不存在")
        if profile_id is None and not profile_name:
            profile_name = "platform-admin"
    else:
        if project_id is None:
            raise HTTPException(status_code=422, detail=f"surface={surface} 需要 project_id")
        ensure_project_access(user, project_id)
        project = await db.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="项目不存在")
    validated_context = _validate_context(context)
    await seed_builtin_profiles(db)
    profile = await get_profile(db, profile_id=profile_id, name=profile_name)
    if not is_admin and profile.name == "platform-admin":
        raise HTTPException(status_code=403, detail="platform-admin 仅管理员可用")
    session_id = uuid.uuid4().hex
    row = AgentSession(
        id=session_id,
        project_id=project_id,
        profile_id=profile.id,
        created_by=getattr(user, "id", None),
        title=(title or goal[:80]).strip()[:200],
        goal=goal,
        status="queued",
        model=None,
        surface=surface,
        context=validated_context,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _session_dict(row, profile_name=profile.name)


async def list_sessions(
    db, user, *, project_id: int | None = None, status: str | None = None,
    surface: str | None = None, limit: int = 50,
) -> list[dict]:
    from app.db_models import AgentProfile, AgentSession, Project

    ensure_project_access(user, project_id)
    stmt = (
        select(AgentSession, AgentProfile.name, Project.name)
        .outerjoin(AgentProfile, AgentProfile.id == AgentSession.profile_id)
        .outerjoin(Project, Project.id == AgentSession.project_id)
        .order_by(AgentSession.created_at.desc())
        .limit(min(max(limit, 1), 200))
    )
    pid_filter = _project_ids_for(user)
    if project_id is not None:
        stmt = stmt.where(AgentSession.project_id == project_id)
    elif pid_filter is not None:
        stmt = stmt.where(
            or_(
                AgentSession.project_id.in_(pid_filter),
                AgentSession.created_by == getattr(user, "id", None),
            )
        )
    if status:
        stmt = stmt.where(AgentSession.status == status)
    if surface:
        if surface == "settings" and getattr(user, "role", None) != "admin":
            raise HTTPException(status_code=403, detail="settings 仅管理员可访问")
        stmt = stmt.where(AgentSession.surface == surface)
    rows = (await db.execute(stmt)).all()
    return [_session_dict(s, profile_name=pn, project_name=prn) for s, pn, prn in rows]


async def get_session_row(db, session_id: str, user=None):
    from app.db_models import AgentSession

    row = await db.get(AgentSession, session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    if user is not None and not _can_access_session(user, row):
        raise _access_denied()
    return row


async def get_session_detail(db, session_id: str, user) -> dict:
    from app.db_models import AgentProfile, Project

    row = await get_session_row(db, session_id, user)
    profile = await db.get(AgentProfile, row.profile_id) if row.profile_id else None
    project = await db.get(Project, row.project_id) if row.project_id else None
    data = _session_dict(row, profile_name=profile.name if profile else None, project_name=project.name if project else None)
    data["recent_events"] = await list_events(db, session_id, after_seq=0, limit=30)
    data["pending_approvals"] = await list_approvals(db, session_id, status="pending", user=user)
    return data


async def add_message(db, session_id: str, user, content: str, role: str = "user") -> dict:
    from app.db_models import AgentEvent, HarnessMessage

    row = await get_session_row(db, session_id, user)
    content = (content or "").strip()
    if not content:
        raise HTTPException(status_code=422, detail="消息不能为空")
    msg = HarnessMessage(session_id=session_id, role=role, content=content[:20000])
    db.add(msg)
    await db.commit()
    await db.refresh(msg)
    seq = await append_event(
        db,
        session_id,
        "user_message",
        {"message_id": msg.id, "content": content[:2000]},
        summary=f"用户：{content[:120]}",
    )
    return {
        "id": msg.id,
        "role": msg.role,
        "content": msg.content,
        "created_at": msg.created_at.isoformat() if msg.created_at else None,
        "seq": seq,
    }


async def append_event(db, session_id: str, type_: str, payload: dict | None = None, summary: str | None = None) -> int:
    """追加事件，seq 从 1 递增。"""
    from app.db_models import AgentEvent

    for _attempt in range(3):
        current = (
            await db.execute(select(func.max(AgentEvent.seq)).where(AgentEvent.session_id == session_id))
        ).scalar() or 0
        ev = AgentEvent(
            session_id=session_id,
            seq=current + 1,
            type=type_,
            payload=payload or {},
            summary=(summary or "")[:2000] or None,
        )
        db.add(ev)
        try:
            await db.commit()
            return ev.seq
        except Exception:  # noqa: BLE001 - 并发 seq 冲突时重试
            await db.rollback()
            logger.debug("事件 seq 冲突，重试 session=%s", session_id)
    # 最后一次直接读取 max 后再写
    current = (
        await db.execute(select(func.max(AgentEvent.seq)).where(AgentEvent.session_id == session_id))
    ).scalar() or 0
    ev = AgentEvent(session_id=session_id, seq=current + 1, type=type_, payload=payload or {}, summary=summary)
    db.add(ev)
    await db.commit()
    return ev.seq


def _event_dict(row) -> dict:
    return {
        "id": row.id,
        "seq": row.seq,
        "type": row.type,
        "payload": row.payload or {},
        "summary": row.summary or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def list_events(db, session_id: str, *, after_seq: int = 0, limit: int = 200) -> list[dict]:
    from app.db_models import AgentEvent

    rows = (
        await db.execute(
            select(AgentEvent)
            .where(AgentEvent.session_id == session_id, AgentEvent.seq > after_seq)
            .order_by(AgentEvent.seq.asc())
            .limit(min(max(limit, 1), 500))
        )
    ).scalars().all()
    return [_event_dict(r) for r in rows]


async def list_approvals(
    db, session_id: str | None = None, *, status: str | None = None, limit: int = 100, user=None
) -> list[dict]:
    from app.db_models import AgentApproval, AgentSession

    stmt = select(AgentApproval).order_by(AgentApproval.created_at.desc()).limit(min(max(limit, 1), 200))
    if session_id:
        stmt = stmt.where(AgentApproval.session_id == session_id)
    if status:
        stmt = stmt.where(AgentApproval.status == status)
    if user is not None and (getattr(user, "role", "") or "") != "admin":
        pid_filter = user.project_ids or []
        cond = [AgentSession.created_by == getattr(user, "id", None)]
        if pid_filter:
            cond.append(AgentSession.project_id.in_(pid_filter))
        stmt = stmt.join(AgentSession, AgentSession.id == AgentApproval.session_id).where(or_(*cond))
    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": r.id,
            "session_id": r.session_id,
            "event_seq": r.event_seq,
            "tool_name": r.tool_name,
            "arguments": r.arguments or {},
            "status": r.status,
            "decided_by": r.decided_by,
            "comment": r.comment,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "decided_at": r.decided_at.isoformat() if r.decided_at else None,
        }
        for r in rows
    ]


async def create_approval(db, session_id: str, *, event_seq: int, tool_name: str, arguments: dict) -> dict:
    from app.db_models import AgentApproval

    row = AgentApproval(
        session_id=session_id,
        event_seq=event_seq,
        tool_name=tool_name,
        arguments=arguments or {},
        status="pending",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {"id": row.id, "session_id": row.session_id, "event_seq": row.event_seq, "tool_name": row.tool_name}


async def get_approval(db, approval_id: int):
    from app.db_models import AgentApproval

    row = await db.get(AgentApproval, approval_id)
    if row is None:
        raise HTTPException(status_code=404, detail="审批不存在")
    return row


async def decide_approval(db, approval_id: int, user, *, approved: bool, comment: str = "") -> dict:
    from app.db_models import AgentApproval

    row = await get_approval(db, approval_id)
    if row.status != "pending":
        raise HTTPException(status_code=409, detail="审批已处理")
    row.status = "approved" if approved else "rejected"
    row.decided_by = getattr(user, "id", None)
    row.comment = (comment or "")[:1000]
    row.decided_at = tz_now()
    await db.commit()
    # 同步文件审批存储（跨进程等待方轮询）
    try:
        from core.agent_harness.approval import decide_file_approval

        decide_file_approval(row.session_id, row.id, approved=approved, comment=row.comment)
    except Exception:  # noqa: BLE001
        logger.warning("同步文件审批失败 approval=%s", approval_id, exc_info=True)
    return {
        "id": row.id,
        "session_id": row.session_id,
        "status": row.status,
        "comment": row.comment,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
    }


async def update_status(db, session_id: str, status: str, *, error: str | None = None) -> None:
    from app.db_models import AgentSession

    values: dict[str, Any] = {"status": status, "heartbeat_at": tz_now(), "updated_at": tz_now()}
    if error is not None:
        values["last_error"] = error[:4000]
    if status in TERMINAL_STATUSES:
        values["finished_at"] = tz_now()
    if status == "running":
        values["started_at"] = func.coalesce(AgentSession.started_at, tz_now())
        values["finished_at"] = None
    await db.execute(update(AgentSession).where(AgentSession.id == session_id).values(**values))
    await db.commit()


async def transition_status(
    db, session_id: str, from_statuses: tuple[str, ...], to_status: str, *, error: str | None = None,
) -> bool:
    """093：带前置状态的条件迁移，避免并发 pause/resume/stop 互相覆盖。"""
    from app.db_models import AgentSession

    values: dict[str, Any] = {"status": to_status, "heartbeat_at": tz_now(), "updated_at": tz_now()}
    if error is not None:
        values["last_error"] = error[:4000]
    if to_status in TERMINAL_STATUSES:
        values["finished_at"] = tz_now()
    if to_status == "running":
        values["started_at"] = func.coalesce(AgentSession.started_at, tz_now())
        values["finished_at"] = None
    result = await db.execute(
        update(AgentSession)
        .where(AgentSession.id == session_id, AgentSession.status.in_(tuple(from_statuses)))
        .values(**values)
    )
    await db.commit()
    return bool(result.rowcount)


async def touch_heartbeat(db, session_id: str) -> None:
    from app.db_models import AgentSession

    await db.execute(
        update(AgentSession)
        .where(AgentSession.id == session_id)
        .values(heartbeat_at=tz_now(), updated_at=tz_now())
    )
    await db.commit()


async def add_artifact(db, session_id: str, *, kind: str, name: str, path: str | None = None, meta: dict | None = None) -> dict:
    from app.db_models import AgentArtifact

    row = AgentArtifact(session_id=session_id, kind=kind, name=name[:255], path=path, meta=meta or {})
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {
        "id": row.id,
        "session_id": row.session_id,
        "kind": row.kind,
        "name": row.name,
        "path": row.path,
        "meta": row.meta or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def list_artifacts(db, session_id: str) -> list[dict]:
    from app.db_models import AgentArtifact

    rows = (
        await db.execute(
            select(AgentArtifact).where(AgentArtifact.session_id == session_id).order_by(AgentArtifact.id.desc())
        )
    ).scalars().all()
    return [
        {
            "id": r.id,
            "kind": r.kind,
            "name": r.name,
            "path": r.path,
            "meta": r.meta or {},
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


async def get_artifact(db, session_id: str, artifact_id: int):
    """按会话取单个产物行；不存在或不属于该会话时 404。"""
    from app.db_models import AgentArtifact

    row = await db.get(AgentArtifact, artifact_id)
    if row is None or row.session_id != session_id:
        raise HTTPException(status_code=404, detail="产物不存在")
    return row


async def recover_orphan_sessions(db) -> int:
    """启动时把所有非终态会话标记 interrupted（P0 会话只在 API 进程内执行）。"""
    from app.db_models import AgentSession

    rows = (
        await db.execute(select(AgentSession).where(AgentSession.status.in_(ACTIVE_STATUSES)))
    ).scalars().all()
    if not rows:
        return 0
    for row in rows:
        row.status = "interrupted"
        row.last_error = "服务重启，会话中断"
        row.finished_at = tz_now()
        try:
            await append_event(
                db,
                row.id,
                "session_interrupted",
                {"reason": "服务重启"},
                summary="服务重启，会话中断",
            )
        except Exception:  # noqa: BLE001
            logger.warning("恢复事件写入失败 session=%s", row.id)
    await db.commit()
    return len(rows)


async def mark_resumed(db, session_id: str) -> bool:
    """093：仅 interrupted → queued；并发恢复只有一个请求能成功。"""
    from app.db_models import AgentSession

    result = await db.execute(
        update(AgentSession)
        .where(AgentSession.id == session_id, AgentSession.status == "interrupted")
        .values(status="queued", last_error=None, finished_at=None, updated_at=tz_now())
    )
    await db.commit()
    return bool(result.rowcount)


def parse_iso(value: str | None):
    if not value:
        return None
    try:
        from datetime import datetime

        return datetime.fromisoformat(value)
    except ValueError:
        return None


def countdown_text(seconds: int) -> str:
    return str(timedelta(seconds=max(seconds, 0)))


def dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)
