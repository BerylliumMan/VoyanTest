"""069：测试数据池 API。"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_async_db
from app.services import data_pools as svc

router = APIRouter(prefix="/api", tags=["data-pools"])


class PoolIn(BaseModel):
    project_id: int
    name: str = Field(min_length=1, max_length=100)
    description: Optional[str] = None
    environment_id: Optional[int] = None
    enabled: bool = True


class PoolPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    description: Optional[str] = None
    environment_id: Optional[int] = None
    enabled: Optional[bool] = None


class ItemIn(BaseModel):
    key: str = Field(min_length=1, max_length=100)
    value: str = ""
    is_secret: bool = False
    description: Optional[str] = None


class ItemPatch(BaseModel):
    key: Optional[str] = Field(default=None, min_length=1, max_length=100)
    value: Optional[str] = None
    is_secret: Optional[bool] = None
    description: Optional[str] = None


@router.get("/projects/{project_id}/data-pools")
async def list_pools(project_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    svc._ensure_project(user, project_id)
    pools = await svc.list_pools(db, project_id)
    result = []
    for p in pools:
        items = await svc.list_items(db, p.id)
        result.append(svc.pool_dict(p, items=items, mask=True))
    return {"items": result}


@router.post("/projects/{project_id}/data-pools", status_code=201)
async def create_pool(project_id: int, data: PoolIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    pool = await svc.create_pool(db, user, project_id, data.model_dump())
    return svc.pool_dict(pool, items=[], mask=True)


@router.get("/data-pools/{pool_id}")
async def get_pool(pool_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    pool = await svc.get_pool(db, pool_id)
    svc._ensure_project(user, pool.project_id)
    items = await svc.list_items(db, pool_id)
    return svc.pool_dict(pool, items=items, mask=True)


@router.patch("/data-pools/{pool_id}")
async def update_pool(pool_id: int, data: PoolPatch, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    pool = await svc.update_pool(db, user, pool_id, data.model_dump(exclude_none=True))
    items = await svc.list_items(db, pool_id)
    return svc.pool_dict(pool, items=items, mask=True)


@router.delete("/data-pools/{pool_id}", status_code=204)
async def delete_pool(pool_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    await svc.delete_pool(db, user, pool_id)
    return None


@router.get("/data-pools/{pool_id}/items")
async def list_items(pool_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    pool = await svc.get_pool(db, pool_id)
    svc._ensure_project(user, pool.project_id)
    items = await svc.list_items(db, pool_id)
    return {"items": [svc.item_dict(i, mask=True) for i in items]}


@router.post("/data-pools/{pool_id}/items", status_code=201)
async def upsert_item(pool_id: int, data: ItemIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    item = await svc.upsert_item(db, user, pool_id, data.model_dump())
    return svc.item_dict(item, mask=True)


@router.patch("/data-pool-items/{item_id}")
async def update_item(item_id: int, data: ItemPatch, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    from app import db_models

    item = await db.get(db_models.TestDataItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="变量不存在")
    pool = await svc.get_pool(db, item.pool_id)
    svc._ensure_project(user, pool.project_id)
    payload = data.model_dump(exclude_none=True)
    if "key" in payload and payload["key"] != item.item_key:
        raise HTTPException(status_code=400, detail="不支持直接修改变量名")
    if "value" in payload:
        item.item_value = str(payload["value"])
    if "is_secret" in payload:
        item.is_secret = bool(payload["is_secret"])
    if "description" in payload:
        item.description = payload["description"]
    await db.commit()
    await db.refresh(item)
    return svc.item_dict(item, mask=True)


@router.delete("/data-pool-items/{item_id}", status_code=204)
async def delete_item(item_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    await svc.delete_item(db, user, item_id)
    return None


@router.get("/data-pools/{pool_id}/resolve")
async def resolve(pool_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    pool = await svc.get_pool(db, pool_id)
    svc._ensure_project(user, pool.project_id)
    return await svc.resolve_values(db, pool_id)
