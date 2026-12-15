"""安全审计回归：setup 守卫、会话签名、跨项目读取/导出/文件/计划、质量关联、harness eval。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.db_models  # noqa: F401
from app.database import Base
from app.models.auth import Session, User
from app.models.batch import RunBatch  # noqa: F401
from app.models.project import Project
from app.models.testcase import TestCase
from app.services import quality_requirements as quality_svc
from app.services import test_plan as plan_svc


@pytest_asyncio.fixture
async def env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        p1 = Project(name="项目一")
        p2 = Project(name="项目二")
        db.add_all([p1, p2])
        await db.flush()
        member = User(
            username="member", password_hash="x", role="tester", status="active",
            project_ids=[p1.id],
        )
        outsider = User(
            username="outsider", password_hash="x", role="tester", status="active",
            project_ids=[],
        )
        db.add_all([member, outsider])
        await db.flush()

        case1 = TestCase(project_id=p1.id, name="用例一", case_kind="ui")
        case2 = TestCase(project_id=p2.id, name="用例二", case_kind="ui")
        db.add_all([case1, case2])
        await db.flush()

        from datetime import timedelta

        from app.tz import now as tz_now

        now = tz_now()
        sess = Session(
            id="sess-1", user_id=member.id, created_at=now,
            expires_at=now + timedelta(hours=1), last_activity=now,
        )
        db.add(sess)

        plan = app.db_models.TestPlan(
            project_id=p1.id, name="计划一", status="draft", created_by=member.id,
        )
        db.add(plan)

        req = app.db_models.QualityRequirement(project_id=p1.id, name="需求一")
        db.add(req)
        await db.commit()
        yield SimpleNamespace(
            db=db, maker=maker, p1=p1, p2=p2, member=member, outsider=outsider,
            case1=case1, case2=case2, sess=sess, plan=plan, req=req,
        )


@pytest.mark.asyncio
async def test_session_cookie_signature_required(env):
    from app.auth import _SESSION_SIG_SEP, _get_validated_session, _sign_session

    db, member, sess = env.db, env.member, env.sess
    fake = SimpleNamespace(cookies={"session_id": sess.id})
    assert await _get_validated_session(db, fake) is None
    signed = f"{sess.id}{_SESSION_SIG_SEP}{_sign_session(sess.id, member.id)}"
    fake_ok = SimpleNamespace(cookies={"session_id": signed})
    got = await _get_validated_session(db, fake_ok)
    assert got is not None and got.id == sess.id


@pytest.mark.asyncio
async def test_setup_database_forbidden_when_configured(monkeypatch):
    from app.routers import setup_router

    monkeypatch.setattr(setup_router, "_is_setup_done", lambda: True)
    cfg = SimpleNamespace(host="127.0.0.1", port=5432, user="u", password="p", database="d")
    with pytest.raises(HTTPException) as exc:
        await setup_router.configure_database(cfg)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_plan_detail_requires_project_access(env):
    db, plan, member, outsider = env.db, env.plan, env.member, env.outsider
    detail = await plan_svc.get_plan_detail(db, plan.id, member)
    assert detail["id"] == plan.id
    with pytest.raises(HTTPException) as exc:
        await plan_svc.get_plan_detail(db, plan.id, outsider)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_export_cases_project_scope(env):
    from app.routers.testcase.crud import export_test_cases

    with pytest.raises(HTTPException) as exc:
        await export_test_cases(project_id=env.p2.id, case_kind=None, user=env.member, db=env.db)
    assert exc.value.status_code in (403, 404)


@pytest.mark.asyncio
async def test_api_files_scope(env):
    from app.crud import api_file as crud_file
    from app.routers.api_test.files import delete_test_file, list_test_files

    f1 = await crud_file.create_test_file(
        env.db, name="a.txt", content=b"a", project_id=env.p1.id, uploaded_by=env.member.id
    )
    f2 = await crud_file.create_test_file(
        env.db, name="b.txt", content=b"b", project_id=env.p2.id, uploaded_by=env.member.id
    )
    listed = await list_test_files(project_id=None, user=env.member, db=env.db)
    ids = {i["id"] for i in listed["items"]}
    assert f1.id in ids and f2.id not in ids
    with pytest.raises(HTTPException) as exc:
        await delete_test_file(f2.id, force=False, user=env.member, db=env.db)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_quality_link_cross_project_rejected(env):
    with pytest.raises(ValueError):
        await quality_svc.link_cases(
            env.db, requirement_id=env.req.id, case_ids=[env.case2.id],
            source="manual", user_id=env.member.id, project_id=env.p1.id,
        )


def test_harness_locator_rejects_arbitrary_code():
    from core.harness.tools import _safe_locator

    for expr in (
        "__import__('os').system('id')",
        "page.locator('x').__class__",
        "page.locator('x').first.evaluate('1+1')",
    ):
        with pytest.raises(ValueError):
            _safe_locator(object(), expr)
