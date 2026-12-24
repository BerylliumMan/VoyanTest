"""098 Harness 首页总览聚合：会话、审批、最近报告、资产健康与待办。

只读；按项目权限过滤（`access` 统一口径）。不调用模型、不写库。
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_, select

from app.db_models import AgentApproval, AgentSession, Project, RunBatch
from app.services.access import allowed_project_ids, ensure_project_access
from app.tz import now as tz_now

RUNNING_STATUSES = ("running", "stopping", "waiting_approval")
QUEUED_STATUSES = ("queued",)
FAILED_BATCH_STATUSES = ("failed", "partial", "cancelled")


def _iso(dt) -> str | None:
    return dt.isoformat() if dt is not None else None


def _session_item(row: AgentSession) -> dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title or "",
        "goal": (row.goal or "")[:400],
        "status": row.status,
        "surface": getattr(row, "surface", None) or "tasks",
        "project_id": row.project_id,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


async def _project_ids(db, user, project_id: int | None) -> list[int]:
    """总览资产健康统计覆盖的项目集合。"""
    if project_id is not None:
        ensure_project_access(user, project_id)
        return [int(project_id)]
    allowed = allowed_project_ids(user)
    if allowed is None:
        rows = (await db.execute(select(Project.id).order_by(Project.id))).scalars().all()
        return [int(x) for x in rows]
    return [int(x) for x in allowed]


async def _pending_approvals(db, user, *, project_id: int | None, is_admin: bool):
    stmt = (
        select(AgentApproval, AgentSession)
        .join(AgentSession, AgentSession.id == AgentApproval.session_id)
        .where(AgentApproval.status == "pending")
    )
    allowed = allowed_project_ids(user)
    if project_id is not None:
        stmt = stmt.where(AgentSession.project_id == int(project_id))
    elif allowed is not None:
        stmt = stmt.where(
            or_(
                AgentSession.project_id.in_(allowed),
                AgentSession.created_by == getattr(user, "id", None),
            )
        )
    if not is_admin:
        stmt = stmt.where(or_(AgentSession.surface.is_(None), AgentSession.surface != "settings"))
    stmt = stmt.order_by(AgentApproval.created_at.desc(), AgentApproval.id.desc()).limit(30)
    rows = (await db.execute(stmt)).all()
    items = []
    for approval, session in rows:
        items.append(
            {
                "id": int(approval.id),
                "session_id": approval.session_id,
                "tool_name": approval.tool_name,
                "session_title": session.title or "",
                "surface": getattr(session, "surface", None) or "tasks",
                "project_id": session.project_id,
                "created_at": _iso(approval.created_at),
            }
        )
    return len(items), items


async def _sessions(db, user, *, project_id: int | None, is_admin: bool):
    stmt = select(AgentSession)
    allowed = allowed_project_ids(user)
    if project_id is not None:
        stmt = stmt.where(AgentSession.project_id == int(project_id))
    elif allowed is not None:
        stmt = stmt.where(
            or_(
                AgentSession.project_id.in_(allowed),
                AgentSession.created_by == getattr(user, "id", None),
            )
        )
    if not is_admin:
        stmt = stmt.where(or_(AgentSession.surface.is_(None), AgentSession.surface != "settings"))
    stmt = stmt.order_by(AgentSession.updated_at.desc(), AgentSession.id.desc())
    rows = (await db.execute(stmt)).scalars().all()
    running = [s for s in rows if str(s.status or "") in RUNNING_STATUSES]
    queued = [s for s in rows if str(s.status or "") in QUEUED_STATUSES]
    return (
        len(running),
        [_session_item(s) for s in running[:8]],
        len(queued),
        [_session_item(s) for s in queued[:8]],
    )


async def _recent_reports(db, user, *, project_id: int | None) -> list[dict[str, Any]]:
    allowed = allowed_project_ids(user)
    stmt = select(RunBatch)
    if project_id is not None:
        stmt = stmt.where(RunBatch.project_id == int(project_id))
    elif allowed is not None:
        stmt = stmt.where(RunBatch.project_id.in_(allowed))
    stmt = stmt.order_by(RunBatch.id.desc()).limit(5)
    rows = (await db.execute(stmt)).scalars().all()
    out = []
    for batch in rows:
        summary = batch.failure_summary if isinstance(batch.failure_summary, dict) else {}
        out.append(
            {
                "batch_id": int(batch.id),
                "id": int(batch.id),
                "name": batch.name or "",
                "status": batch.status,
                "total_cases": batch.total_cases,
                "passed": batch.passed,
                "failed": batch.failed,
                "project_id": batch.project_id,
                "failure_summary": summary,
                "created_at": _iso(batch.created_at),
                "finished_at": _iso(batch.finished_at),
            }
        )
    return out


async def _asset_health(db, user, project_ids: list[int]) -> dict[str, Any]:
    from app.services.harness_assets import case_health

    totals = {
        "projects": 0,
        "total": 0,
        "ui": 0,
        "api": 0,
        "functional": 0,
        "no_assert": 0,
        "no_steps": 0,
        "never_run": 0,
        "recently_failing": 0,
        "steps_total": 0,
        "steps_with_assertions": 0,
        "assertions_total": 0,
    }
    for pid in project_ids:
        try:
            health = await case_health(db, int(pid), user=user)
        except HTTPException:
            continue
        totals["projects"] += 1
        totals["total"] += int(health.get("total") or 0)
        by_kind = health.get("by_kind") or {}
        for kind in ("ui", "api", "functional"):
            totals[kind] += int(by_kind.get(kind) or 0)
        totals["no_assert"] += int(health.get("cases_without_assertions") or 0)
        totals["no_steps"] += int(health.get("cases_without_steps") or 0)
        totals["never_run"] += int(health.get("never_run") or 0)
        totals["recently_failing"] += int(health.get("recently_failing") or 0)
        totals["steps_total"] += int(health.get("steps_total") or 0)
        totals["steps_with_assertions"] += int(health.get("steps_with_assertions") or 0)
        totals["assertions_total"] += int(health.get("assertions_total") or 0)
    return totals


async def _todo(
    db,
    user,
    *,
    project_id: int | None,
    pending_count: int,
    approval_items: list[dict[str, Any]],
    recent_reports: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    todo: list[dict[str, Any]] = []
    for item in approval_items[:3]:
        todo.append(
            {
                "kind": "approval",
                "label": f"待审批：{item['tool_name']}（{item['session_title'] or '未命名会话'}）",
                "target": f"/harness?session={item['session_id']}",
                "project_id": item.get("project_id"),
            }
        )
    for report in recent_reports:
        if str(report.get("status") or "") in FAILED_BATCH_STATUSES and int(report.get("failed") or 0) > 0:
            todo.append(
                {
                    "kind": "report",
                    "label": f"批次 #{report['batch_id']} 失败 {report['failed']} 条，待分析",
                    "target": f"/harness/reports/{report['batch_id']}",
                    "project_id": report.get("project_id"),
                }
            )
    try:
        from app.services.my_tasks import list_my_tasks

        data = await list_my_tasks(db, user, filter="todo", project_id=project_id, page=1, size=5)
        for item in (data.get("items") or [])[:5]:
            due = item.get("due_date") or ""
            overdue = "（已逾期）" if item.get("overdue") else ""
            todo.append(
                {
                    "kind": "plan_task",
                    "label": f"待办用例「{item.get('case_name') or ''}」· {item.get('status') or ''}{overdue}",
                    "target": f"/plans?plan_id={item.get('plan_id')}",
                    "project_id": item.get("project_id"),
                    "due_date": due or None,
                }
            )
    except HTTPException:
        pass
    # 审批多但未列完时提示剩余数量（不展开明细）
    if pending_count > len(approval_items[:3]):
        todo.insert(
            3,
            {
                "kind": "approval_more",
                "label": f"另有 {pending_count - len(approval_items[:3])} 条审批待处理",
                "target": "/harness",
            },
        )
    return todo[:10]


async def overview(db, user, *, project_id: int | None = None) -> dict[str, Any]:
    """首页总览聚合；project_id 为空时按用户可访问项目聚合。"""
    pid: int | None = None
    if project_id is not None:
        ensure_project_access(user, project_id)
        pid = int(project_id)
    is_admin = getattr(user, "role", None) == "admin"

    pending_count, approval_items = await _pending_approvals(db, user, project_id=pid, is_admin=is_admin)
    running_count, running_items, queued_count, queued_items = await _sessions(
        db, user, project_id=pid, is_admin=is_admin
    )
    reports = await _recent_reports(db, user, project_id=pid)
    project_ids = await _project_ids(db, user, pid)
    health = await _asset_health(db, user, project_ids)
    todo = await _todo(
        db,
        user,
        project_id=pid,
        pending_count=pending_count,
        approval_items=approval_items,
        recent_reports=reports,
    )
    return {
        "project_id": pid,
        "pending_approvals": pending_count,
        "pending_approval_items": approval_items,
        "running_sessions": running_count,
        "running_session_items": running_items,
        "queued_sessions": queued_count,
        "queued_session_items": queued_items,
        "recent_reports": reports,
        "asset_health": health,
        "todo": todo,
        "generated_at": tz_now().isoformat(),
    }
