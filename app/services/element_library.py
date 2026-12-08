# app/services/element_library.py
"""080 元素库服务：CRUD、从用例同步、AI 自愈写回。"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db_models
from app.services.test_plan import ensure_project_access
from core.locator_chain import (
    MAX_CHAIN, candidate_to_python, normalize_candidate, normalize_chain, parse_locator,
)


def _dict(e: db_models.UiElement) -> dict[str, Any]:
    return {
        "id": e.id,
        "project_id": e.project_id,
        "parent_id": e.parent_id,
        "name": e.name,
        "description": e.description,
        "is_folder": bool(e.is_folder),
        "locator_type": e.locator_type,
        "locator_value": e.locator_value,
        "locator_chain": e.locator_chain or [],
        "shared": bool(e.shared),
        "created_by": e.created_by,
        "created_at": e.created_at,
        "updated_at": e.updated_at,
    }


async def get_element_or_404(db: AsyncSession, element_id: int) -> db_models.UiElement:
    row = (await db.execute(select(db_models.UiElement).where(db_models.UiElement.id == element_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="元素不存在")
    return row


async def list_elements(db: AsyncSession, user, project_id: int, *, parent_id: int | None = None,
                        keyword: str | None = None, include_folders: bool = True) -> list[dict[str, Any]]:
    ensure_project_access(user, project_id)
    q = select(db_models.UiElement).where(db_models.UiElement.project_id == int(project_id))
    if parent_id is not None:
        q = q.where(db_models.UiElement.parent_id == int(parent_id))
    if not include_folders:
        q = q.where(db_models.UiElement.is_folder.is_(False))
    if keyword:
        like = f"%{keyword.strip()}%"
        q = q.where(db_models.UiElement.name.ilike(like))
    q = q.order_by(db_models.UiElement.is_folder.desc(), db_models.UiElement.name.asc())
    rows = (await db.execute(q)).scalars().all()
    return [_dict(r) for r in rows]


async def create_element(db: AsyncSession, user, project_id: int, *, name: str, is_folder: bool = False,
                         parent_id: int | None = None, description: str | None = None,
                         locator_type: str = "css", locator_value: str | None = None,
                         locator_chain: list[Any] | None = None, shared: bool = True) -> dict[str, Any]:
    ensure_project_access(user, project_id)
    name = (name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="名称不能为空")
    if parent_id is not None:
        parent = await get_element_or_404(db, int(parent_id))
        if parent.project_id != int(project_id) or not parent.is_folder:
            raise HTTPException(status_code=400, detail="父级必须是本项目文件夹")
    primary = parse_locator(locator_value, locator_type=locator_type) if locator_value else None
    chain = normalize_chain(locator_chain, primary=primary)
    if not is_folder and not chain:
        raise HTTPException(status_code=400, detail="元素至少需要一个定位器")
    row = db_models.UiElement(
        project_id=int(project_id), parent_id=parent_id, name=name, description=description,
        is_folder=bool(is_folder), locator_type=locator_type or "css",
        locator_value=locator_value, locator_chain=chain, shared=bool(shared),
        created_by=getattr(user, "id", None),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _dict(row)


async def update_element(db: AsyncSession, user, element_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    row = await get_element_or_404(db, element_id)
    ensure_project_access(user, row.project_id)
    if "name" in payload and payload["name"] is not None:
        row.name = str(payload["name"]).strip() or row.name
    for k in ("description", "shared", "parent_id"):
        if k in payload and payload[k] is not None:
            setattr(row, k, payload[k])
    if "locator_type" in payload and payload["locator_type"]:
        row.locator_type = str(payload["locator_type"])
    if "locator_value" in payload:
        row.locator_value = payload["locator_value"]
    if "locator_chain" in payload:
        primary = parse_locator(row.locator_value, locator_type=row.locator_type) if row.locator_value else None
        row.locator_chain = normalize_chain(payload.get("locator_chain"), primary=primary)
    elif "locator_value" in payload and payload.get("locator_value"):
        primary = parse_locator(row.locator_value, locator_type=row.locator_type)
        row.locator_chain = normalize_chain(row.locator_chain, primary=primary)
    if not row.is_folder and not (row.locator_chain or row.locator_value):
        raise HTTPException(status_code=400, detail="元素至少需要一个定位器")
    await db.commit()
    await db.refresh(row)
    return _dict(row)


async def delete_element(db: AsyncSession, user, element_id: int) -> None:
    row = await get_element_or_404(db, element_id)
    ensure_project_access(user, row.project_id)
    children = (await db.execute(
        select(db_models.UiElement.id).where(db_models.UiElement.parent_id == row.id)
    )).scalars().all()
    if children:
        raise HTTPException(status_code=409, detail="文件夹下还有元素，请先清空")
    await db.delete(row)
    await db.commit()


async def sync_from_case(db: AsyncSession, user, case_id: int) -> dict[str, Any]:
    """扫描用例步骤的语义 locator，按名称去重写入元素库。"""
    case = (await db.execute(select(db_models.TestCase).where(db_models.TestCase.id == int(case_id)))).scalar_one_or_none()
    if case is None:
        raise HTTPException(status_code=404, detail="用例不存在")
    ensure_project_access(user, case.project_id)
    steps = (await db.execute(
        select(db_models.TestStep).where(db_models.TestStep.case_id == case.id).order_by(db_models.TestStep.step_order)
    )).scalars().all()
    existing = (await db.execute(
        select(db_models.UiElement).where(
            db_models.UiElement.project_id == case.project_id,
            db_models.UiElement.parent_id.is_(None),
        )
    )).scalars().all()
    by_name = {e.name: e for e in existing}
    added = skipped = 0
    created_ids: list[int] = []
    for st in steps:
        ss = st.structured_step if isinstance(st.structured_step, dict) else {}
        loc = ss.get("playwright_locator")
        if not loc:
            continue
        cand = parse_locator(str(loc))
        expr = candidate_to_python(cand) if cand else None
        if not cand or not expr:
            continue
        name = str(ss.get("target_name") or st.description or "").strip()
        if not name:
            skipped += 1
            continue
        if name in by_name:
            skipped += 1
            continue
        row = db_models.UiElement(
            project_id=case.project_id, parent_id=None, name=name[:200],
            description=st.description, is_folder=False, locator_type=cand["type"],
            locator_value=expr, locator_chain=[cand], shared=True, created_by=getattr(user, "id", None),
        )
        db.add(row)
        await db.flush()
        by_name[name] = row
        created_ids.append(row.id)
        added += 1
    await db.commit()
    linked = await attach_elements_to_case(db, user, case.id)
    return {"case_id": case.id, "added": added, "skipped": skipped,
            "element_ids": created_ids, "linked_steps": linked}


async def attach_elements_to_case(db: AsyncSession, user, case_id: int) -> int:
    """把元素库条目按名称回填到用例步骤 structured_step（element_id + locator_chain）。"""
    case = (await db.execute(select(db_models.TestCase).where(db_models.TestCase.id == int(case_id)))).scalar_one_or_none()
    if case is None:
        raise HTTPException(status_code=404, detail="用例不存在")
    ensure_project_access(user, case.project_id)
    elements = (await db.execute(
        select(db_models.UiElement).where(
            db_models.UiElement.project_id == case.project_id,
            db_models.UiElement.is_folder.is_(False),
        )
    )).scalars().all()
    by_name = {e.name: e for e in elements}
    steps = (await db.execute(
        select(db_models.TestStep).where(db_models.TestStep.case_id == case.id)
    )).scalars().all()
    attached = 0
    for st in steps:
        ss = st.structured_step if isinstance(st.structured_step, dict) else {}
        if not ss:
            continue
        el = by_name.get(str(ss.get("target_name") or "").strip())
        if el is None or not el.locator_chain:
            continue
        st.structured_step = {**ss, "element_id": el.id, "locator_chain": el.locator_chain}
        attached += 1
    if attached:
        await db.commit()
    return attached


async def heal_element(db: AsyncSession, user, element_id: int, new_locator: str) -> dict[str, Any]:
    """AI 自愈写回：新定位为主，旧主定位降级进候选链。"""
    row = await get_element_or_404(db, element_id)
    ensure_project_access(user, row.project_id)
    new_c = parse_locator(new_locator, strict=True)
    new_expr = candidate_to_python(new_c) if new_c else None
    if not new_c or not new_expr:
        raise HTTPException(status_code=400, detail="无法解析新定位器")
    old_primary = normalize_candidate(parse_locator(row.locator_value, locator_type=row.locator_type)) if row.locator_value else None
    old_chain = list(row.locator_chain or [])
    if old_primary:
        old_chain = [old_primary] + old_chain
    chain = normalize_chain([new_c] + old_chain)
    row.locator_type = new_c["type"]
    row.locator_value = new_expr
    row.locator_chain = chain[:MAX_CHAIN]
    await db.commit()
    await db.refresh(row)
    return _dict(row)
