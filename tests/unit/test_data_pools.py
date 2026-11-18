"""069：测试数据池脱敏与环境隔离。"""
from __future__ import annotations

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.data_pool import TestDataItem, TestDataPool
from app.models.project import Project
from app.models.auth import User
from app.services import data_pools as svc


class _Admin:
    id = 1
    role = "admin"
    project_ids = None


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as session:
        session.add(User(id=1, username="admin", password_hash="x", role="admin", status="active"))
        session.add(Project(id=1, name="p1"))
        await session.commit()
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_masking_and_resolve(db):
    pool = await svc.create_pool(db, _Admin(), 1, {"name": "登录数据", "environment_id": None})
    plain = await svc.upsert_item(db, _Admin(), pool.id, {"key": "username", "value": "alice"})
    secret = await svc.upsert_item(db, _Admin(), pool.id, {"key": "password", "value": "s3cret", "is_secret": True})
    assert svc.item_dict(plain)["value"] == "alice"
    assert svc.item_dict(secret)["value"] == "******"
    assert svc.item_dict(secret, mask=False)["value"] == "s3cret"
    resolved = await svc.resolve_values(db, pool.id)
    assert resolved["values"] == {"username": "alice", "password": "s3cret"}
    dumped = svc.pool_dict(pool, items=await svc.list_items(db, pool.id))
    assert dumped["item_count"] == 2


@pytest.mark.asyncio
async def test_environment_isolation(db):
    pool = await svc.create_pool(db, _Admin(), 1, {"name": "测试环境数据", "environment_id": 56})
    await svc.upsert_item(db, _Admin(), pool.id, {"key": "base_url", "value": "http://demo"})
    values = await svc.validate_for_run(db, pool_id=pool.id, project_id=1, environment_id=56)
    assert values == {"base_url": "http://demo"}
    with pytest.raises(HTTPException) as exc:
        await svc.validate_for_run(db, pool_id=pool.id, project_id=1, environment_id=99)
    assert exc.value.status_code == 400
    assert "环境不一致" in exc.value.detail
    with pytest.raises(HTTPException) as exc2:
        await svc.validate_for_run(db, pool_id=pool.id, project_id=1, environment_id=None)
    assert exc2.value.status_code == 400


@pytest.mark.asyncio
async def test_duplicate_and_project_scope(db):
    await svc.create_pool(db, _Admin(), 1, {"name": "dup"})
    with pytest.raises(HTTPException) as exc:
        await svc.create_pool(db, _Admin(), 1, {"name": "dup"})
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_cross_project_pool_rejected(db):
    pool = await svc.create_pool(db, _Admin(), 1, {"name": "p1-pool"})
    with pytest.raises(HTTPException) as exc:
        await svc.validate_for_run(db, pool_id=pool.id, project_id=2, environment_id=None)
    assert exc.value.status_code == 400
    assert "不属于当前项目" in exc.value.detail
