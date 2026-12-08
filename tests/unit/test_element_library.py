"""080：元素库、定位链解析、用例同步与 AI 自愈写回。"""
from __future__ import annotations

import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.models.auth import User
from app.models.project import Project
from app.models.testcase import TestCase, TestStep
from app.services import element_library as svc
from core.locator_chain import (
    candidate_to_python, normalize_chain, parse_locator,
)


@pytest_asyncio.fixture
async def db():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.db_models  # noqa: F401
    from app.database import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


@pytest_asyncio.fixture
async def ctx(db):
    project = Project(name="元素库项目")
    other = Project(name="其他项目")
    db.add_all([project, other])
    await db.flush()
    user = User(username="e80", password_hash="x", role="tester", status="active",
                project_ids=[project.id])
    outsider = User(username="out80", password_hash="x", role="tester", status="active",
                    project_ids=[other.id])
    db.add_all([user, outsider])
    await db.flush()
    return {"db": db, "project": project, "other": other, "user": user, "outsider": outsider}


def test_parse_and_chain():
    c = parse_locator('page.get_by_role("button", name="保存")')
    assert c == {"type": "role", "role": "button", "name": "保存"}
    assert candidate_to_python(c) == "page.get_by_role('button', name='保存')"
    assert parse_locator('get_by_placeholder("请输入用户名")')["value"] == "请输入用户名"
    chain = normalize_chain([
        {"type": "css", "value": "#save"},
        {"type": "role", "role": "button", "name": "保存"},
        {"type": "role", "role": "button", "name": "保存"},
    ], primary={"type": "role", "role": "button", "name": "保存"})
    assert len(chain) == 2
    assert chain[0]["type"] == "role"


@pytest.mark.asyncio
async def test_crud_and_permission(ctx):
    db, user, outsider, project = ctx["db"], ctx["user"], ctx["outsider"], ctx["project"]
    folder = await svc.create_element(db, user, project.id, name="登录页", is_folder=True)
    el = await svc.create_element(
        db, user, project.id, name="登录按钮", parent_id=folder["id"],
        locator_value='page.get_by_role("button", name="登录")',
    )
    assert el["locator_chain"][0]["name"] == "登录"
    rows = await svc.list_elements(db, user, project.id)
    assert len(rows) == 2
    with pytest.raises(HTTPException) as e:
        await svc.list_elements(db, outsider, project.id)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        await svc.delete_element(db, user, folder["id"])
    assert e.value.status_code == 409


@pytest.mark.asyncio
async def test_sync_from_case_and_heal(ctx):
    db, user, project = ctx["db"], ctx["user"], ctx["project"]
    case = TestCase(project_id=project.id, name="同步用例", project_case_number=1)
    db.add(case)
    await db.flush()
    db.add_all([
        TestStep(case_id=case.id, step_order=1, description="点击保存",
                 structured_step={"action": "click", "target_name": "保存",
                                  "playwright_locator": 'get_by_role("button", name="保存")'}),
        TestStep(case_id=case.id, step_order=2, description="输入用户名",
                 structured_step={"action": "fill", "target_name": "用户名",
                                  "playwright_locator": 'get_by_role("textbox", name="用户名")'}),
        TestStep(case_id=case.id, step_order=3, description="无定位步骤"),
    ])
    await db.commit()
    res = await svc.sync_from_case(db, user, case.id)
    assert res["added"] == 2 and res["skipped"] == 0
    assert res["linked_steps"] == 2
    res2 = await svc.sync_from_case(db, user, case.id)
    assert res2["added"] == 0 and res2["skipped"] == 2
    rows = await svc.list_elements(db, user, project.id)
    save = [r for r in rows if r["name"] == "保存"][0]
    healed = await svc.heal_element(db, user, save["id"], 'get_by_test_id("save-btn")')
    assert healed["locator_value"] == "page.get_by_test_id('save-btn')"
    assert any(c["type"] == "role" for c in healed["locator_chain"])
    assert len(healed["locator_chain"]) == 2
    with pytest.raises(HTTPException) as e:
        await svc.heal_element(db, user, save["id"], "not a locator ???")
    assert e.value.status_code == 400
