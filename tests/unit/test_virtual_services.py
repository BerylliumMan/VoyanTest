"""069：服务虚拟化 URL 重写。"""
from __future__ import annotations

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.project import Project
from app.services import virtual_services as svc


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
        session.add(Project(id=1, name="p1"))
        await session.commit()
        yield session
    await engine.dispose()


def test_apply_rewrites_longest_prefix_and_copy():
    spec = {"steps": [{"request": {"url": "https://api.example.com/v1/users?x=1"}}]}
    rewrites = [
        {"match_prefix": "https://api.example.com", "target_prefix": "http://stub:9000"},
        {"match_prefix": "https://api.example.com/v1", "target_prefix": "http://stub:9001"},
    ]
    out = svc.apply_url_rewrites(spec, rewrites)
    assert out["steps"][0]["request"]["url"] == "http://stub:9001/users?x=1"
    # 原 spec 不被修改
    assert spec["steps"][0]["request"]["url"].startswith("https://api.example.com/v1")


def test_apply_rewrites_noop():
    spec = {"steps": [{"request": {"url": "http://localhost/health"}}]}
    assert svc.apply_url_rewrites(spec, []) is spec
    out = svc.apply_url_rewrites(spec, [{"match_prefix": "https://other", "target_prefix": "http://x"}])
    assert out["steps"][0]["request"]["url"] == "http://localhost/health"


@pytest.mark.asyncio
async def test_resolve_rewrite_environment_scope(db):
    global_svc = await svc.create_service(db, _Admin(), 1, {"match_prefix": "https://a", "target_prefix": "http://stub-a"})
    env_svc = await svc.create_service(db, _Admin(), 1, {"match_prefix": "https://b", "target_prefix": "http://stub-b", "environment_id": 56})
    disabled = await svc.create_service(db, _Admin(), 1, {"match_prefix": "https://c", "target_prefix": "http://stub-c", "enabled": False})
    rewrites = await svc.resolve_rewrites(db, project_id=1, environment_id=56)
    prefixes = {r["match_prefix"] for r in rewrites}
    assert "https://a" in prefixes and "https://b" in prefixes and "https://c" not in prefixes
    rewrites2 = await svc.resolve_rewrites(db, project_id=1, environment_id=99)
    assert {r["match_prefix"] for r in rewrites2} == {"https://a"}


@pytest.mark.asyncio
async def test_create_service_validates_prefix(db):
    with pytest.raises(HTTPException) as exc:
        await svc.create_service(db, _Admin(), 1, {"match_prefix": "ftp://x", "target_prefix": "http://y"})
    assert exc.value.status_code == 400
