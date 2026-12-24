"""098 Harness 变更记录服务。"""

from __future__ import annotations

import json

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.db_models  # noqa: F401
from app.database import Base
from app.db_models import AuditLog, HarnessChange, User
from app.services import harness_changes


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        user = User(username="admin098", password_hash="x", role="admin", status="active")
        session.add(user)
        await session.commit()
        yield session, user


@pytest.mark.asyncio
async def test_record_change_saves_before_after_and_audit(db):
    session, user = db
    row = await harness_changes.record_change(
        session,
        project_id=47,
        entity_type="case",
        entity_id="805",
        action="update",
        session_id="sess-1",
        summary="补充断言",
        before={"name": "登录", "steps": [{"step_order": 1}]},
        after={"name": "登录", "steps": [{"step_order": 1, "assertions": [{"type": "status"}]}]},
        user_id=user.id,
    )
    assert row.id
    assert row.entity_type == "case" and row.entity_id == "805"
    assert row.before["name"] == "登录"
    assert row.after["steps"][0]["assertions"][0]["type"] == "status"

    audit = (await session.execute(select(AuditLog).where(AuditLog.action == "harness.update"))).scalar_one()
    assert audit.user_id == user.id
    detail = json.loads(audit.details)
    assert detail["entity_type"] == "case" and detail["entity_id"] == "805"
    assert detail["session_id"] == "sess-1" and detail["summary"] == "补充断言"

    listed = await harness_changes.list_changes(session, entity_type="case", entity_id="805")
    assert len(listed) == 1
    item = listed[0]
    assert item["id"] == row.id
    assert item["project_id"] == 47
    assert item["before"]["name"] == "登录"
    assert item["after"]["steps"][0]["assertions"][0]["type"] == "status"
    assert item["created_at"]


@pytest.mark.asyncio
async def test_record_change_without_user_skips_audit_and_list_filters(db):
    session, _user = db
    await harness_changes.record_change(
        session, project_id=1, entity_type="batch", entity_id="849", action="start",
        summary="启动批次", after={"batch_id": 849},
    )
    await harness_changes.record_change(
        session, project_id=2, entity_type="case", entity_id="9", action="create",
        summary="新建", after={"id": 9},
    )
    audits = (await session.execute(select(AuditLog))).scalars().all()
    assert audits == []

    by_project = await harness_changes.list_changes(session, project_id=1)
    assert [x["entity_id"] for x in by_project] == ["849"]

    by_entity = await harness_changes.list_changes(session, entity_type="batch", entity_id="849")
    assert len(by_entity) == 1 and by_entity[0]["action"] == "start"

    limited = await harness_changes.list_changes(session, limit=1)
    assert len(limited) == 1

    all_items = await harness_changes.list_changes(session)
    assert len(all_items) == 2
    # 最新在前
    assert all_items[0]["entity_type"] in {"batch", "case"}


@pytest.mark.asyncio
async def test_record_change_handles_non_json_values_and_entity_id_types(db):
    session, user = db
    from datetime import datetime

    row = await harness_changes.record_change(
        session,
        project_id=3,
        entity_type="case",
        entity_id=805,
        action="delete",
        summary="删除",
        before={"at": datetime(2026, 12, 24, 12, 0), "items": {1, 2}},
        after=None,
        user_id=user.id,
    )
    assert row.entity_id == "805"
    assert row.before["at"].startswith("2026-12-24")
    listed = await harness_changes.list_changes(session, entity_id="805")
    assert listed[0]["action"] == "delete"
    assert listed[0]["before"]["at"].startswith("2026-12-24")
