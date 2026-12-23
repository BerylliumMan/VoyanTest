"""097 Harness 协作团队服务：创建、查询、事件、取消与恢复。"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, or_, select, update

from app.services.access import ensure_project_access_optional
from app.tz import now as tz_now

logger = logging.getLogger(__name__)

TEAM_STATUSES = {"queued", "planning", "running", "reviewing", "completed", "failed", "cancelled"}
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
ACTIVE_STATUSES = {"queued", "planning", "running", "reviewing"}
TASK_STATUSES = {"queued", "running", "completed", "failed", "cancelled"}


def _can_access_team(user, row) -> bool:
    if user is None:
        return True
    if (getattr(user, "role", "") or "") == "admin":
        return True
    if row.created_by is not None and row.created_by == getattr(user, "id", None):
        return True
    if row.project_id is None:
        return False
    return row.project_id in (getattr(user, "project_ids", None) or [])


def _project_ids_for(user) -> list[int] | None:
    if getattr(user, "role", "") == "admin":
        return None
    return getattr(user, "project_ids", None) or []


def task_dict(row) -> dict:
    return {
        "id": row.id,
        "team_id": row.team_id,
        "seq": row.seq,
        "title": row.title or "",
        "goal": row.goal or "",
        "profile_id": row.profile_id,
        "status": row.status,
        "session_id": row.session_id,
        "result_summary": row.result_summary or "",
        "error": row.error,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
    }


def team_dict(row, *, project_name: str | None = None, profile_name: str | None = None) -> dict:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "project_name": project_name,
        "created_by": row.created_by,
        "title": row.title or "",
        "goal": row.goal or "",
        "status": row.status,
        "max_parallel": int(row.max_parallel or 2),
        "worker_profile_id": row.worker_profile_id,
        "reviewer_profile_id": row.reviewer_profile_id,
        "worker_profile_name": profile_name,
        "reviewer_verdict": row.reviewer_verdict,
        "summary": row.summary or "",
        "report_path": row.report_path,
        "error": row.error,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def append_team_event(db, team_id: str, type_: str, payload: dict | None = None, summary: str | None = None) -> int:
    from app.db_models import HarnessTeamEvent

    for _attempt in range(3):
        current = (
            await db.execute(select(func.max(HarnessTeamEvent.seq)).where(HarnessTeamEvent.team_id == team_id))
        ).scalar() or 0
        ev = HarnessTeamEvent(
            team_id=team_id,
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
            logger.debug("团队事件 seq 冲突，重试 team=%s", team_id)
    current = (
        await db.execute(select(func.max(HarnessTeamEvent.seq)).where(HarnessTeamEvent.team_id == team_id))
    ).scalar() or 0
    ev = HarnessTeamEvent(team_id=team_id, seq=current + 1, type=type_, payload=payload or {}, summary=summary)
    db.add(ev)
    await db.commit()
    return ev.seq


async def list_team_events(db, team_id: str, *, after_seq: int = 0, limit: int = 200) -> list[dict]:
    from app.db_models import HarnessTeamEvent

    rows = (
        await db.execute(
            select(HarnessTeamEvent)
            .where(HarnessTeamEvent.team_id == team_id, HarnessTeamEvent.seq > after_seq)
            .order_by(HarnessTeamEvent.seq.asc())
            .limit(min(max(limit, 1), 500))
        )
    ).scalars().all()
    return [
        {
            "id": r.id,
            "seq": r.seq,
            "type": r.type,
            "payload": r.payload or {},
            "summary": r.summary or "",
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


async def create_team(
    db,
    user,
    *,
    goal: str,
    project_id: int | None = None,
    title: str = "",
    profile_name: str | None = "test-engineer",
    max_parallel: int = 2,
) -> dict:
    from app.db_models import AgentProfile, HarnessTeam, Project

    from app.services.agent_harness import get_profile, seed_builtin_profiles

    goal = (goal or "").strip()
    if not goal:
        raise HTTPException(status_code=422, detail="goal 不能为空")
    ensure_project_access_optional(user, project_id)
    project = None
    if project_id is not None:
        project = await db.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="项目不存在")
    await seed_builtin_profiles(db)
    try:
        worker = await get_profile(db, name=profile_name or "test-engineer")
    except HTTPException:
        worker = await get_profile(db, name="test-engineer")
    try:
        reviewer = await get_profile(db, name="test-engineer")
    except HTTPException:
        reviewer = worker
    try:
        parallel = int(max_parallel)
    except (TypeError, ValueError):
        parallel = 2
    parallel = max(1, min(parallel, 4))
    row = HarnessTeam(
        id=uuid.uuid4().hex,
        project_id=project_id,
        created_by=getattr(user, "id", None),
        title=(title or goal[:80]).strip()[:200],
        goal=goal,
        status="queued",
        max_parallel=parallel,
        worker_profile_id=worker.id,
        reviewer_profile_id=reviewer.id,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return team_dict(row, project_name=getattr(project, "name", None), profile_name=worker.name)


async def list_teams(db, user, *, project_id: int | None = None, status: str | None = None, limit: int = 50) -> list[dict]:
    from app.db_models import HarnessTeam, Project

    ensure_project_access_optional(user, project_id)
    stmt = (
        select(HarnessTeam, Project.name)
        .outerjoin(Project, Project.id == HarnessTeam.project_id)
        .order_by(HarnessTeam.created_at.desc())
        .limit(min(max(limit, 1), 200))
    )
    pid_filter = _project_ids_for(user)
    if project_id is not None:
        stmt = stmt.where(HarnessTeam.project_id == project_id)
    elif pid_filter is not None:
        stmt = stmt.where(
            or_(
                HarnessTeam.project_id.in_(pid_filter or [-1]),
                HarnessTeam.created_by == getattr(user, "id", None),
            )
        )
    if status:
        stmt = stmt.where(HarnessTeam.status == status)
    rows = (await db.execute(stmt)).all()
    return [team_dict(t, project_name=pn) for t, pn in rows]


async def get_team_row(db, team_id: str, user=None):
    from app.db_models import HarnessTeam

    row = await db.get(HarnessTeam, team_id)
    if row is None:
        raise HTTPException(status_code=404, detail="协作任务不存在")
    if user is not None and not _can_access_team(user, row):
        raise HTTPException(status_code=403, detail="无权访问该协作任务")
    return row


async def get_team_detail(db, team_id: str, user) -> dict:
    from app.db_models import AgentProfile, AgentSession, HarnessTeamTask, Project

    row = await get_team_row(db, team_id, user)
    project = await db.get(Project, row.project_id) if row.project_id else None
    profile = await db.get(AgentProfile, row.worker_profile_id) if row.worker_profile_id else None
    data = team_dict(row, project_name=getattr(project, "name", None), profile_name=getattr(profile, "name", None))
    tasks = (
        await db.execute(select(HarnessTeamTask).where(HarnessTeamTask.team_id == team_id).order_by(HarnessTeamTask.seq.asc()))
    ).scalars().all()
    task_items = [task_dict(t) for t in tasks]
    session_ids = [t["session_id"] for t in task_items if t.get("session_id")]
    sessions = {}
    pending_approvals: list[dict] = []
    if session_ids:
        sess_rows = (await db.execute(select(AgentSession).where(AgentSession.id.in_(session_ids)))).scalars().all()
        sessions = {
            s.id: {
                "id": s.id,
                "status": s.status,
                "turns_used": s.turns_used,
                "tool_calls_used": s.tool_calls_used,
                "last_error": s.last_error,
                "started_at": s.started_at.isoformat() if s.started_at else None,
                "finished_at": s.finished_at.isoformat() if s.finished_at else None,
            }
            for s in sess_rows
        }
        from app.db_models import AgentApproval

        approvals = (
            await db.execute(
                select(AgentApproval)
                .where(AgentApproval.session_id.in_(session_ids), AgentApproval.status == "pending")
                .order_by(AgentApproval.id.asc())
            )
        ).scalars().all()
        pending_approvals = [
            {
                "id": a.id,
                "session_id": a.session_id,
                "tool_name": a.tool_name,
                "arguments": a.arguments or {},
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in approvals
        ]
    for item in task_items:
        item["session"] = sessions.get(item.get("session_id") or "")
    data["tasks"] = task_items
    data["events"] = await list_team_events(db, team_id, limit=200)
    data["pending_approvals"] = pending_approvals
    return data


async def set_team_status(db, team_id: str, status: str, *, error: str | None = None, summary: str | None = None,
                          reviewer_verdict: str | None = None, report_path: str | None = None) -> None:
    from app.db_models import HarnessTeam

    row = await db.get(HarnessTeam, team_id)
    if row is None:
        return
    row.status = status
    if error is not None:
        row.error = error[:4000]
    if summary is not None:
        row.summary = summary[:8000]
    if reviewer_verdict is not None:
        row.reviewer_verdict = reviewer_verdict
    if report_path is not None:
        row.report_path = report_path
    if status in TERMINAL_STATUSES:
        row.finished_at = tz_now()
    await db.commit()


async def cancel_team(db, team_id: str, user) -> dict:
    """取消团队：排队任务直接取消；运行中子会话转 cancelled 并拒绝待审批。"""
    from app.db_models import AgentSession, HarnessTeamTask

    from app.services import agent_harness as session_svc

    row = await get_team_row(db, team_id, user)
    if row.status in TERMINAL_STATUSES:
        return team_dict(row)
    row.status = "cancelled"
    row.finished_at = tz_now()
    tasks = (
        await db.execute(select(HarnessTeamTask).where(HarnessTeamTask.team_id == team_id))
    ).scalars().all()
    session_ids: list[str] = []
    for task in tasks:
        if task.status == "queued":
            task.status = "cancelled"
            task.finished_at = tz_now()
        elif task.session_id:
            session_ids.append(task.session_id)
    await db.commit()

    for sid in session_ids:
        sess = await db.get(AgentSession, sid)
        if sess is None or sess.status in session_svc.TERMINAL_STATUSES:
            continue
        non_terminal = tuple(s for s in session_svc.SESSION_STATUSES if s not in session_svc.TERMINAL_STATUSES)
        if await session_svc.transition_status(db, sid, non_terminal, "cancelled"):
            await session_svc.append_event(db, sid, "session_stopped", {"reason": "team_cancelled"}, summary="团队任务取消")
        for approval in await session_svc.list_approvals(db, sid, status="pending", limit=50):
            try:
                await session_svc.decide_approval(db, approval["id"], user, approved=False, comment="团队任务已取消")
            except Exception:  # noqa: BLE001
                logger.warning("取消团队时拒绝审批失败 approval=%s", approval.get("id"), exc_info=True)
    await append_team_event(db, team_id, "team_cancelled", {}, summary="用户取消协作任务")
    return team_dict(row)


async def recover_orphan_teams(db) -> int:
    """worker 重启时把非终态团队与子任务收敛为 failed，避免永远排队的假象。"""
    from app.db_models import HarnessTeam, HarnessTeamTask

    now = tz_now()
    teams = (
        await db.execute(select(HarnessTeam).where(HarnessTeam.status.in_(tuple(ACTIVE_STATUSES))))
    ).scalars().all()
    for team in teams:
        team.status = "failed"
        team.error = "worker 重启，协作任务中断"
        team.finished_at = now
    tasks = (
        await db.execute(select(HarnessTeamTask).where(HarnessTeamTask.status.in_(("queued", "running"))))
    ).scalars().all()
    for task in tasks:
        task.status = "failed"
        task.error = task.error or "worker 重启，子任务中断"
        task.finished_at = now
    if teams or tasks:
        await db.commit()
    return len(teams)
