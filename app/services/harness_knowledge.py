"""097 Harness 知识库：自动沉淀、检索与上下文注入。"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_, select

from app.services.access import allowed_project_ids, ensure_project_access_optional

logger = logging.getLogger(__name__)

CONTENT_MAX = 8000


def _knowledge_dict(row) -> dict:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "title": row.title or "",
        "content": row.content or "",
        "tags": row.tags or "",
        "source_session_id": row.source_session_id,
        "source_team_id": row.source_team_id,
        "created_by": row.created_by,
        "enabled": bool(row.enabled),
        "use_count": int(row.use_count or 0),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _token_filter(query: str):
    from app.db_models import HarnessKnowledge

    tokens = [t for t in (query or "").strip().split() if t][:8]
    if not tokens:
        return None
    conditions = []
    for token in tokens:
        like = f"%{token[:64]}%"
        conditions.append(or_(HarnessKnowledge.title.ilike(like), HarnessKnowledge.content.ilike(like), HarnessKnowledge.tags.ilike(like)))
    return or_(*conditions)


async def list_knowledge(
    db,
    user,
    *,
    project_id: int | None = None,
    keyword: str | None = None,
    limit: int = 100,
) -> list[dict]:
    from app.db_models import HarnessKnowledge

    ensure_project_access_optional(user, project_id)
    stmt = select(HarnessKnowledge).where(HarnessKnowledge.enabled.is_(True))
    if project_id is not None:
        stmt = stmt.where(or_(HarnessKnowledge.project_id == project_id, HarnessKnowledge.project_id.is_(None)))
    else:
        allowed = allowed_project_ids(user)
        if allowed is not None:
            stmt = stmt.where(
                or_(
                    HarnessKnowledge.project_id.in_(allowed or [-1]),
                    HarnessKnowledge.created_by == getattr(user, "id", None),
                )
            )
    token_filter = _token_filter(keyword or "")
    if token_filter is not None:
        stmt = stmt.where(token_filter)
    stmt = stmt.order_by(HarnessKnowledge.created_at.desc()).limit(min(max(limit, 1), 200))
    rows = (await db.execute(stmt)).scalars().all()
    return [_knowledge_dict(r) for r in rows]


async def create_knowledge(
    db,
    user,
    *,
    project_id: int | None,
    title: str,
    content: str,
    tags: str = "",
    source_session_id: str | None = None,
    source_team_id: str | None = None,
) -> dict:
    from app.db_models import HarnessKnowledge, Project

    ensure_project_access_optional(user, project_id)
    if project_id is not None:
        if await db.get(Project, project_id) is None:
            raise HTTPException(status_code=404, detail="项目不存在")
    title = (title or "").strip()[:200]
    content = (content or "").strip()
    if not content:
        raise HTTPException(status_code=422, detail="知识内容不能为空")
    if len(content) > CONTENT_MAX:
        content = content[:CONTENT_MAX]
    row = HarnessKnowledge(
        project_id=project_id,
        title=title or content[:40],
        content=content,
        tags=(tags or "").strip()[:200],
        source_session_id=source_session_id,
        source_team_id=source_team_id,
        created_by=getattr(user, "id", None),
        enabled=True,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _knowledge_dict(row)


async def delete_knowledge(db, user, knowledge_id: int) -> dict:
    from app.db_models import HarnessKnowledge

    row = await db.get(HarnessKnowledge, knowledge_id)
    if row is None:
        raise HTTPException(status_code=404, detail="知识不存在")
    if getattr(user, "role", "") != "admin" and row.created_by != getattr(user, "id", None):
        ensure_project_access_optional(user, row.project_id)
    await db.delete(row)
    await db.commit()
    return {"id": knowledge_id, "deleted": True}


async def search_knowledge(
    db,
    user,
    *,
    project_id: int | None,
    query: str,
    limit: int = 5,
) -> list[dict]:
    """Agent/上下文检索：按关键词匹配标题/正文/标签，优先项目内知识。"""
    from app.db_models import HarnessKnowledge

    ensure_project_access_optional(user, project_id)
    stmt = select(HarnessKnowledge).where(HarnessKnowledge.enabled.is_(True))
    if project_id is not None:
        stmt = stmt.where(or_(HarnessKnowledge.project_id == project_id, HarnessKnowledge.project_id.is_(None)))
    token_filter = _token_filter(query or "")
    if token_filter is not None:
        stmt = stmt.where(token_filter)
    stmt = stmt.order_by(HarnessKnowledge.use_count.desc(), HarnessKnowledge.created_at.desc()).limit(min(max(limit, 1), 20))
    rows = (await db.execute(stmt)).scalars().all()
    return [_knowledge_dict(r) for r in rows]


async def relevant_knowledge(db, project_id: int | None, goal: str = "", *, limit: int = 5) -> list[dict]:
    """供 Agent 上下文注入：优先关键词命中，不足时用最近知识补齐。"""
    from app.db_models import HarnessKnowledge

    base = select(HarnessKnowledge).where(HarnessKnowledge.enabled.is_(True))
    if project_id is not None:
        base = base.where(or_(HarnessKnowledge.project_id == project_id, HarnessKnowledge.project_id.is_(None)))
    picked: list = []
    token_filter = _token_filter(goal or "")
    if token_filter is not None:
        stmt = base.where(token_filter).order_by(HarnessKnowledge.use_count.desc(), HarnessKnowledge.created_at.desc()).limit(limit)
        picked = list((await db.execute(stmt)).scalars().all())
    if len(picked) < limit:
        seen = {r.id for r in picked}
        stmt = base.order_by(HarnessKnowledge.use_count.desc(), HarnessKnowledge.created_at.desc()).limit(limit * 2)
        for row in (await db.execute(stmt)).scalars().all():
            if row.id in seen:
                continue
            picked.append(row)
            if len(picked) >= limit:
                break
    return [_knowledge_dict(r) for r in picked]


async def auto_capture_session(db, session_row, summary: str, status: str) -> dict | None:
    """完成会话自动沉淀一条知识（按 source_session_id 幂等；团队子会话不重复沉淀）。"""
    from app.db_models import HarnessKnowledge

    if status != "completed" or not (summary or "").strip():
        return None
    if getattr(session_row, "team_id", None):
        # 团队子会话由审阅结论统一沉淀，避免噪声
        return None
    existing = (
        await db.execute(select(HarnessKnowledge).where(HarnessKnowledge.source_session_id == session_row.id))
    ).scalars().first()
    if existing is not None:
        return _knowledge_dict(existing)
    title = (session_row.title or session_row.goal or "会话结论").strip()[:120]
    content = f"测试目标：{session_row.goal or '（未记录）'}\n\n结论：{summary.strip()[:4000]}"
    row = HarnessKnowledge(
        project_id=session_row.project_id,
        title=f"会话结论：{title}"[:200],
        content=content,
        tags="harness,auto",
        source_session_id=session_row.id,
        created_by=session_row.created_by,
        enabled=True,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _knowledge_dict(row)


async def capture_team_summary(
    db,
    *,
    team_row,
    summary: str,
    tasks: list[dict],
    verdict: str,
) -> dict | None:
    """团队审阅完成后沉淀一条团队级知识（按 source_team_id 幂等）。"""
    from app.db_models import HarnessKnowledge

    if not (summary or "").strip():
        return None
    existing = (
        await db.execute(select(HarnessKnowledge).where(HarnessKnowledge.source_team_id == team_row.id))
    ).scalars().first()
    if existing is not None:
        return _knowledge_dict(existing)
    task_lines = "\n".join(
        f"- {t.get('title') or ''}：{t.get('status') or ''} — {str(t.get('result_summary') or '')[:300]}"
        for t in tasks[:8]
    )
    content = f"团队目标：{team_row.goal or '（未记录）'}\n\n审阅结论（{verdict}）：{summary.strip()[:3000]}\n\n子任务：\n{task_lines}"
    row = HarnessKnowledge(
        project_id=team_row.project_id,
        title=f"团队结论：{(team_row.title or team_row.goal or '协作任务')[:120]}"[:200],
        content=content[:CONTENT_MAX],
        tags="harness,team,auto",
        source_team_id=team_row.id,
        created_by=team_row.created_by,
        enabled=True,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _knowledge_dict(row)
