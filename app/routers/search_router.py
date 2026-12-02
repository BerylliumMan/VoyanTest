"""073：全局搜索（Ctrl+K）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import String, cast, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db_models
from app.auth import get_current_user, get_user_project_filter
from app.database import get_async_db

router = APIRouter(prefix="/api/search", tags=["全局搜索"])


def _proj_filter(stmt, column, allowed):
    if allowed is not None:
        stmt = stmt.where(column.in_(allowed))
    return stmt


@router.get("")
async def global_search(
    q: str = Query(min_length=1, max_length=100),
    limit: int = Query(5, ge=1, le=20),
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
) -> dict:
    """聚合搜索：用例/测试计划/执行批次/接口定义/UI 页面。"""
    allowed = get_user_project_filter(user)
    like = f"%{q}%"
    groups: list[dict] = []

    async def project_names(ids: set[int]) -> dict[int, str]:
        ids = {i for i in ids if i}
        if not ids:
            return {}
        rows = (await db.execute(
            select(db_models.Project.id, db_models.Project.name).where(db_models.Project.id.in_(ids))
        )).all()
        return {int(i): str(n or "") for i, n in rows}

    # 测试用例
    stmt = select(db_models.TestCase).where(db_models.TestCase.name.ilike(like)).order_by(db_models.TestCase.id.desc()).limit(limit)
    stmt = _proj_filter(stmt, db_models.TestCase.project_id, allowed)
    cases = (await db.execute(stmt)).scalars().all()
    names = await project_names({c.project_id for c in cases})
    groups.append({
        "type": "case", "label": "测试用例", "items": [
            {
                "id": c.id, "title": c.name, "subtitle": names.get(c.project_id, ""),
                "project_id": c.project_id, "extra": getattr(c, "case_kind", "") or "ui",
            } for c in cases
        ],
    })

    # 测试计划
    stmt = select(db_models.TestPlan).where(db_models.TestPlan.name.ilike(like)).order_by(db_models.TestPlan.id.desc()).limit(limit)
    stmt = _proj_filter(stmt, db_models.TestPlan.project_id, allowed)
    plans = (await db.execute(stmt)).scalars().all()
    names = await project_names({p.project_id for p in plans})
    groups.append({
        "type": "plan", "label": "测试计划", "items": [
            {"id": p.id, "title": p.name, "subtitle": names.get(p.project_id, ""), "project_id": p.project_id, "extra": p.status}
            for p in plans
        ],
    })

    # 执行批次
    stmt = select(db_models.RunBatch).where(
        or_(db_models.RunBatch.name.ilike(like), cast(db_models.RunBatch.id, String) == q)
    ).order_by(db_models.RunBatch.id.desc()).limit(limit)
    stmt = _proj_filter(stmt, db_models.RunBatch.project_id, allowed)
    batches = (await db.execute(stmt)).scalars().all()
    names = await project_names({b.project_id for b in batches})
    groups.append({
        "type": "batch", "label": "执行批次", "items": [
            {"id": b.id, "title": f"#{b.id} {b.name or ''}".strip(), "subtitle": names.get(b.project_id, ""),
             "project_id": b.project_id, "extra": b.status}
            for b in batches
        ],
    })

    # 接口定义
    stmt = select(db_models.ApiDefinition).where(
        or_(db_models.ApiDefinition.name.ilike(like), db_models.ApiDefinition.path.ilike(like))
    ).order_by(db_models.ApiDefinition.id.desc()).limit(limit)
    stmt = _proj_filter(stmt, db_models.ApiDefinition.project_id, allowed)
    defs = (await db.execute(stmt)).scalars().all()
    names = await project_names({d.project_id for d in defs})
    groups.append({
        "type": "api_definition", "label": "接口定义", "items": [
            {"id": d.id, "title": f"{d.method} {d.path}", "subtitle": names.get(d.project_id, ""),
             "project_id": d.project_id, "extra": d.name}
            for d in defs
        ],
    })

    # UI 页面
    stmt = select(db_models.UiPage).where(
        or_(db_models.UiPage.route.ilike(like), db_models.UiPage.name.ilike(like), db_models.UiPage.page_title.ilike(like))
    ).order_by(db_models.UiPage.id.desc()).limit(limit)
    stmt = _proj_filter(stmt, db_models.UiPage.project_id, allowed)
    pages = (await db.execute(stmt)).scalars().all()
    names = await project_names({p.project_id for p in pages})
    groups.append({
        "type": "ui_page", "label": "UI 页面", "items": [
            {"id": p.id, "title": f"{p.route}", "subtitle": names.get(p.project_id, ""),
             "project_id": p.project_id, "extra": p.page_title or p.name}
            for p in pages
        ],
    })

    groups = [g for g in groups if g["items"]]
    return {"q": q, "groups": groups}
