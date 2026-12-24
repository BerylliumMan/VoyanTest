"""098 会话 surface/context 门禁与 Profile 种子行为。"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

from app.models.agent_harness import AgentProfile, AgentSession
from app.models.auth import User
from app.models.project import Project
from app.services import agent_harness as svc
from app.tz import now as tz_now


@pytest_asyncio.fixture
async def env():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.db_models  # noqa: F401
    from app.database import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        project = Project(name="098 项目")
        other = Project(name="098 其他项目")
        db.add_all([project, other])
        await db.flush()
        admin = User(username="admin", password_hash="x", role="admin", status="active")
        member = User(username="member", password_hash="x", role="tester", status="active", project_ids=[project.id])
        outsider = User(username="outsider", password_hash="x", role="tester", status="active", project_ids=[other.id])
        db.add_all([admin, member, outsider])
        await db.commit()
        yield SimpleNamespace(db=db, admin=admin, member=member, outsider=outsider, project=project, other=other)


@pytest.mark.asyncio
async def test_settings_session_admin_only_and_defaults_to_platform_admin(env):
    db = env.db
    with pytest.raises(HTTPException) as exc:
        await svc.create_session(db, env.member, goal="体检", surface="settings")
    assert exc.value.status_code == 403

    data = await svc.create_session(db, env.admin, goal="体检", surface="settings", context={"tab": "health"})
    assert data["surface"] == "settings"
    assert data["profile_name"] == "platform-admin"
    assert data["project_id"] is None
    assert data["context"] == {"tab": "health"}

    row = await db.get(AgentSession, data["id"])
    assert row.surface == "settings" and row.context == {"tab": "health"}


@pytest.mark.asyncio
async def test_business_surfaces_require_project_and_membership(env):
    db = env.db

    for surface in ("assets", "execution", "reports"):
        with pytest.raises(HTTPException) as exc:
            await svc.create_session(db, env.member, goal="x", surface=surface)
        assert exc.value.status_code == 422

        with pytest.raises(HTTPException) as exc2:
            await svc.create_session(
                db, env.outsider, goal="x", surface=surface, project_id=env.project.id,
            )
        assert exc2.value.status_code == 403

    with pytest.raises(HTTPException) as exc3:
        await svc.create_session(db, env.member, goal="x", project_id=env.project.id, surface="bogus")
    assert exc3.value.status_code == 422

    ok = await svc.create_session(
        db, env.member, goal="补断言", surface="assets", project_id=env.project.id,
        context={"surface": "assets", "project_id": env.project.id, "tab": "functional", "selected_ids": [805]},
    )
    assert ok["project_id"] == env.project.id
    assert ok["surface"] == "assets"
    assert ok["context"]["tab"] == "functional"


@pytest.mark.asyncio
async def test_context_whitelist_and_size_limit(env):
    db = env.db
    with pytest.raises(HTTPException) as exc:
        await svc.create_session(
            db, env.member, goal="x", project_id=env.project.id, surface="tasks",
            context={"evil": "rm -rf"},
        )
    assert exc.value.status_code == 422

    with pytest.raises(HTTPException) as exc2:
        await svc.create_session(
            db, env.member, goal="x", project_id=env.project.id, surface="tasks",
            context={"filters": {"pad": "x" * 9000}},
        )
    assert exc2.value.status_code == 422

    with pytest.raises(HTTPException) as exc3:
        await svc.create_session(
            db, env.member, goal="x", project_id=env.project.id, surface="tasks", context=["not", "dict"],
        )
    assert exc3.value.status_code == 422

    ok = await svc.create_session(
        db, env.member, goal="x", project_id=env.project.id, surface="tasks",
        context={"surface": "tasks", "project_id": env.project.id, "filters": {"status": "failed"}},
    )
    assert ok["context"]["filters"] == {"status": "failed"}


@pytest.mark.asyncio
async def test_seed_builtin_profiles_preserves_user_modified(env):
    db = env.db
    await svc.seed_builtin_profiles(db)
    rows = (await db.execute(select(AgentProfile))).scalars().all()
    by_name = {r.name: r for r in rows}
    assert {"ui-executor", "ui-healer", "test-engineer", "platform-admin"} <= set(by_name)

    # 模拟用户改过 test-engineer：updated_at 晚于 created_at
    row = by_name["test-engineer"]
    row.max_turns = 99
    row.updated_at = tz_now() + timedelta(seconds=5)
    await db.commit()

    await svc.seed_builtin_profiles(db)
    await db.refresh(row)
    assert row.max_turns == 99

    # platform-admin 仅 admin 可选；非 admin 指定 profile_name=platform-admin 被拒绝
    with pytest.raises(HTTPException) as exc:
        await svc.create_session(
            db, env.member, goal="x", project_id=env.project.id, surface="tasks",
            profile_name="platform-admin",
        )
    assert exc.value.status_code == 403

    # admin 在业务域显式使用 platform-admin 可以
    data = await svc.create_session(
        db, env.admin, goal="x", project_id=env.project.id, surface="tasks",
        profile_name="platform-admin",
    )
    assert data["profile_name"] == "platform-admin"

    # 新建 platform-admin 会话时用于 admin 的 settings 默认 profile
    s = await svc.create_session(db, env.admin, goal="检查", surface="settings")
    assert s["profile_name"] == "platform-admin"
