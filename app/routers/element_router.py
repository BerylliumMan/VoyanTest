# app/routers/element_router.py
"""080 元素库 API。"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_async_db
from app.services import element_library as svc

router = APIRouter(prefix="/api", tags=["元素库"])


class ElementCreate(BaseModel):
    project_id: int
    name: str = Field(min_length=1, max_length=200)
    description: Optional[str] = None
    is_folder: bool = False
    parent_id: Optional[int] = None
    locator_type: str = "css"
    locator_value: Optional[str] = None
    locator_chain: Optional[list[Any]] = None
    shared: bool = True


class ElementUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    shared: Optional[bool] = None
    parent_id: Optional[int] = None
    locator_type: Optional[str] = None
    locator_value: Optional[str] = None
    locator_chain: Optional[list[Any]] = None


class HealRequest(BaseModel):
    locator: str = Field(min_length=1)


@router.get("/projects/{project_id}/elements")
async def list_elements(project_id: int, parent_id: Optional[int] = None, keyword: Optional[str] = None,
                       include_folders: bool = True, db: AsyncSession = Depends(get_async_db),
                       user=Depends(get_current_user)):
    return await svc.list_elements(db, user, project_id, parent_id=parent_id, keyword=keyword,
                                   include_folders=include_folders)


@router.post("/elements", status_code=201)
async def create_element(body: ElementCreate, db: AsyncSession = Depends(get_async_db),
                         user=Depends(get_current_user)):
    return await svc.create_element(
        db, user, body.project_id, name=body.name, description=body.description,
        is_folder=body.is_folder, parent_id=body.parent_id, locator_type=body.locator_type,
        locator_value=body.locator_value, locator_chain=body.locator_chain, shared=body.shared,
    )


@router.get("/elements/{element_id}")
async def get_element(element_id: int, db: AsyncSession = Depends(get_async_db),
                      user=Depends(get_current_user)):
    row = await svc.get_element_or_404(db, element_id)
    svc.ensure_project_access(user, row.project_id)
    return svc._dict(row)


@router.patch("/elements/{element_id}")
async def update_element(element_id: int, body: ElementUpdate, db: AsyncSession = Depends(get_async_db),
                         user=Depends(get_current_user)):
    payload = body.model_dump(exclude_none=True)
    return await svc.update_element(db, user, element_id, payload)


@router.delete("/elements/{element_id}", status_code=204)
async def delete_element(element_id: int, db: AsyncSession = Depends(get_async_db),
                         user=Depends(get_current_user)):
    await svc.delete_element(db, user, element_id)
    return None


@router.post("/elements/sync-from-case/{case_id}")
async def sync_from_case(case_id: int, db: AsyncSession = Depends(get_async_db),
                         user=Depends(get_current_user)):
    return await svc.sync_from_case(db, user, case_id)


@router.post("/elements/{element_id}/heal")
async def heal_element(element_id: int, body: HealRequest, db: AsyncSession = Depends(get_async_db),
                       user=Depends(get_current_user)):
    return await svc.heal_element(db, user, element_id, body.locator)

@router.post("/elements/sync-project/{project_id}")
async def sync_project_elements(
    project_id: int,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    """081：批量把项目内 UI 用例的语义 locator 同步到元素库并回填绑定。"""
    from sqlalchemy import select

    from app import db_models
    from app.services.element_library import (
        attach_elements_to_case,
        ensure_project_access,
        sync_from_case,
    )

    ensure_project_access(user, project_id)
    rows = (
        await db.execute(
            select(db_models.TestCase).where(
                db_models.TestCase.project_id == project_id,
                db_models.TestCase.case_kind == "ui",
            )
        )
    ).scalars().all()
    cases = 0
    added = 0
    skipped = 0
    attached = 0
    for tc in rows:
        try:
            res = await sync_from_case(db, user, tc.id)
            added += int(res.get("added") or 0)
            skipped += int(res.get("skipped") or 0)
            attached += int(await attach_elements_to_case(db, user, tc.id) or 0)
            cases += 1
        except Exception:  # noqa: BLE001
            import logging as _logging

            _logging.getLogger(__name__).warning(
                "批量同步元素失败 case_id=%s", tc.id, exc_info=True
            )
    return {"cases": cases, "added": added, "skipped": skipped, "attached": attached}
