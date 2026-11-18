"""069：测试数据池服务（脱敏、执行注入、环境隔离校验）。"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db_models
from app.auth import get_user_project_filter

MASK = "******"


def _ensure_project(user, project_id: int) -> None:
    allowed = get_user_project_filter(user)
    if allowed is not None and project_id not in allowed:
        raise HTTPException(status_code=404, detail="项目不存在或无权访问")


def item_dict(item, *, mask: bool = True) -> dict:
    secret = bool(item.is_secret)
    return {
        "id": item.id,
        "pool_id": item.pool_id,
        "key": item.item_key,
        "value": MASK if (secret and mask) else item.item_value,
        "is_secret": secret,
        "description": item.description,
    }


def pool_dict(pool, *, items=None, mask: bool = True) -> dict:
    data = {
        "id": pool.id,
        "project_id": pool.project_id,
        "environment_id": pool.environment_id,
        "name": pool.name,
        "description": pool.description,
        "enabled": bool(pool.enabled),
        "created_by": pool.created_by,
        "created_at": pool.created_at.isoformat() if pool.created_at else None,
        "updated_at": pool.updated_at.isoformat() if pool.updated_at else None,
    }
    if items is not None:
        data["items"] = [item_dict(i, mask=mask) for i in items]
        data["item_count"] = len(items)
    return data


async def get_pool(db: AsyncSession, pool_id: int) -> db_models.TestDataPool:
    pool = await db.get(db_models.TestDataPool, pool_id)
    if pool is None:
        raise HTTPException(status_code=404, detail="数据池不存在")
    return pool


async def list_items(db: AsyncSession, pool_id: int) -> list:
    rows = await db.execute(
        select(db_models.TestDataItem)
        .where(db_models.TestDataItem.pool_id == pool_id)
        .order_by(db_models.TestDataItem.id)
    )
    return list(rows.scalars().all())


async def list_pools(db: AsyncSession, project_id: int) -> list:
    rows = await db.execute(
        select(db_models.TestDataPool)
        .where(db_models.TestDataPool.project_id == project_id)
        .order_by(db_models.TestDataPool.id.desc())
    )
    return list(rows.scalars().all())


async def create_pool(db: AsyncSession, user, project_id: int, data: dict):
    _ensure_project(user, project_id)
    name = (data.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="数据池名称不能为空")
    exists = await db.execute(
        select(db_models.TestDataPool).where(
            db_models.TestDataPool.project_id == project_id,
            db_models.TestDataPool.name == name,
        )
    )
    if exists.scalars().first() is not None:
        raise HTTPException(status_code=409, detail="同名数据池已存在")
    pool = db_models.TestDataPool(
        project_id=project_id,
        name=name,
        description=data.get("description"),
        environment_id=data.get("environment_id"),
        enabled=bool(data.get("enabled", True)),
        created_by=getattr(user, "id", None),
    )
    db.add(pool)
    await db.commit()
    await db.refresh(pool)
    return pool


async def update_pool(db: AsyncSession, user, pool_id: int, data: dict):
    pool = await get_pool(db, pool_id)
    _ensure_project(user, pool.project_id)
    if "name" in data and data["name"] is not None:
        name = str(data["name"]).strip()
        if not name:
            raise HTTPException(status_code=400, detail="数据池名称不能为空")
        pool.name = name
    for key in ("description", "environment_id", "enabled"):
        if key in data and data[key] is not None:
            setattr(pool, key, data[key])
    await db.commit()
    await db.refresh(pool)
    return pool


async def delete_pool(db: AsyncSession, user, pool_id: int) -> None:
    pool = await get_pool(db, pool_id)
    _ensure_project(user, pool.project_id)
    await db.delete(pool)
    await db.commit()


async def upsert_item(db: AsyncSession, user, pool_id: int, data: dict):
    pool = await get_pool(db, pool_id)
    _ensure_project(user, pool.project_id)
    key = (data.get("key") or "").strip()
    if not key:
        raise HTTPException(status_code=400, detail="变量名不能为空")
    if len(key) > 100:
        raise HTTPException(status_code=400, detail="变量名过长")
    rows = await db.execute(
        select(db_models.TestDataItem).where(
            db_models.TestDataItem.pool_id == pool_id,
            db_models.TestDataItem.item_key == key,
        )
    )
    item = rows.scalars().first()
    if item is None:
        item = db_models.TestDataItem(pool_id=pool_id, item_key=key)
        db.add(item)
    item.item_value = "" if data.get("value") is None else str(data["value"])
    if "is_secret" in data and data["is_secret"] is not None:
        item.is_secret = bool(data["is_secret"])
    if "description" in data:
        item.description = data["description"]
    await db.commit()
    await db.refresh(item)
    return item


async def delete_item(db: AsyncSession, user, item_id: int) -> None:
    item = await db.get(db_models.TestDataItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="变量不存在")
    pool = await get_pool(db, item.pool_id)
    _ensure_project(user, pool.project_id)
    await db.delete(item)
    await db.commit()


async def resolve_values(db: AsyncSession, pool_id: int) -> dict:
    pool = await get_pool(db, pool_id)
    items = await list_items(db, pool_id)
    return {
        "pool_id": pool.id,
        "name": pool.name,
        "environment_id": pool.environment_id,
        "values": {i.item_key: i.item_value for i in items},
    }


async def validate_for_run(
    db: AsyncSession,
    *,
    pool_id: int,
    project_id: int,
    environment_id: int | None,
) -> dict:
    """校验数据池可用于本次执行，返回运行变量。

    - 数据池必须属于同一项目且 enabled
    - 数据池绑定环境时，执行环境必须一致（环境隔离）
    """
    pool = await get_pool(db, pool_id)
    if pool.project_id != project_id:
        raise HTTPException(status_code=400, detail="数据池不属于当前项目")
    if not pool.enabled:
        raise HTTPException(status_code=400, detail="数据池已禁用")
    if pool.environment_id and environment_id and pool.environment_id != environment_id:
        raise HTTPException(status_code=400, detail="数据池与执行环境不一致，已阻止跨环境执行")
    if pool.environment_id and not environment_id:
        raise HTTPException(status_code=400, detail="数据池绑定环境，请指定相同环境后执行")
    items = await list_items(db, pool_id)
    return {i.item_key: i.item_value for i in items}
