# tests/contract/test_gen_import.py
"""``POST /api/gen/import`` 契约测试。

覆盖目标:
- 鉴权
- 从内存 _sessions 取数据(快速路径)
- 从 DB 落库数据取(慢速路径) - 各种 fallback 字段
- 404: 记录不存在
- 400: 分析未完成
- 404: 项目不存在
- selected_ids 过滤
- imported_count 累加 + 首次 project_id 回填
"""
from __future__ import annotations

import json
import contextlib

import pytest
import pytest_asyncio
from sqlalchemy import select

from app import db_models
from app.routers.gen import state
from app.gen import models as gen_models


class _SyncLock:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


@pytest_asyncio.fixture(autouse=True)
async def _reset(db):
    state._sessions.clear()
    original_state_lock = state._lock
    sync_lock = _SyncLock()
    state._lock = sync_lock
    from app.routers.gen import import_routes as ir_mod
    original = ir_mod._lock
    ir_mod._lock = sync_lock
    yield
    state._sessions.clear()
    state._lock = original_state_lock
    ir_mod._lock = original
    try:
        for table in (
            db_models.TestCase.__table__,
            db_models.TestStep.__table__,
            db_models.Module.__table__,
            db_models.GenTestCase.__table__,
            db_models.GenFunctionalPoint.__table__,
            db_models.GenSession.__table__,
        ):
            await db.execute(table.delete())
        await db.commit()
    except Exception:
        await db.rollback()


async def _make_db_session(db, sid, status="completed", project_id=None, tcs=None):
    record = db_models.GenSession(
        id=sid,
        filename="a.md",
        filenames=json.dumps(["a.md"]),
        project_id=project_id,
        status=status,
    )
    db.add(record)
    await db.flush()
    tcs = tcs or []
    for i, t in enumerate(tcs):
        db.add(db_models.GenTestCase(
            session_id=sid,
            test_case_id=t.get("test_case_id", f"TC-{i}"),
            module=t.get("module", "m"),
            title=t.get("title", f"用例{i}"),
            preconditions=t.get("preconditions"),
            test_steps=t.get("test_steps", "1. step"),
            expected_result=t.get("expected_result", "ok"),
            priority=t.get("priority", "中"),
        ))
    await db.commit()
    await db.refresh(record)
    return record


# ==================== 鉴权 ====================

class TestAuth:
    @pytest.mark.asyncio
    async def test_import_requires_auth(self, client):
        resp = client.post("/api/gen/import", json={
            "session_id": "x", "project_id": 1
        })
        assert resp.status_code == 401


# ==================== 内存快速路径 ====================

class TestInMemoryPath:
    @pytest.mark.asyncio
    async def test_import_from_in_memory_session(self, client, admin_cookies, sample_project):
        """in-memory 完成的 session → 直接用 session.test_cases。"""
        sid = "in-mem-1"
        tcs = [
            gen_models.TestCase(test_case_id="TC-1", module="M", title="t1",
                                preconditions="p1", test_steps="1. s1\n2. s2",
                                expected_result="r1", priority="高"),
        ]
        state._sessions[sid] = gen_models.AnalysisSession(
            session_id=sid, filename="a.md", status="completed", test_cases=tcs
        )
        pid = sample_project["id"]
        resp = client.post("/api/gen/import", json={
            "session_id": sid, "project_id": pid,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["imported_count"] == 1
        assert isinstance(data["test_case_ids"], list) and len(data["test_case_ids"]) == 1

    @pytest.mark.asyncio
    async def test_import_from_in_memory_session_not_completed_falls_through(self, client, admin_cookies, db, sample_project):
        """in-memory 状态不是 completed → 走到 DB 路径。"""
        sid = "in-mem-2"
        state._sessions[sid] = gen_models.AnalysisSession(
            session_id=sid, filename="a.md", status="analyzing"
        )
        await _make_db_session(db, sid, status="analyzing")
        pid = sample_project["id"]
        resp = client.post("/api/gen/import", json={
            "session_id": sid, "project_id": pid,
        }, cookies=admin_cookies)
        assert resp.status_code == 400


# ==================== DB 慢速路径 ====================

class TestDbPath:
    @pytest.mark.asyncio
    async def test_import_from_db_session(self, client, admin_cookies, db, sample_project):
        sid = "db-1"
        await _make_db_session(db, sid, status="completed", tcs=[
            {"test_case_id": "TC-A", "title": "用例A", "module": "M1",
             "test_steps": "1. step1", "priority": "高"},
            {"test_case_id": "TC-B", "title": "用例B", "module": "M1",
             "test_steps": "1. step1", "priority": "中"},
        ])
        pid = sample_project["id"]
        resp = client.post("/api/gen/import", json={
            "session_id": sid, "project_id": pid,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["imported_count"] == 2
        assert len(data["test_case_ids"]) == 2

    @pytest.mark.asyncio
    async def test_import_record_not_found(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.post("/api/gen/import", json={
            "session_id": "ghost", "project_id": pid,
        }, cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_import_session_not_completed(self, client, admin_cookies, db, sample_project):
        sid = "db-pending"
        await _make_db_session(db, sid, status="analyzing")
        pid = sample_project["id"]
        resp = client.post("/api/gen/import", json={
            "session_id": sid, "project_id": pid,
        }, cookies=admin_cookies)
        assert resp.status_code == 400
        assert "尚未完成" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_import_project_not_found(self, client, admin_cookies, db):
        sid = "db-no-proj"
        await _make_db_session(db, sid, status="completed")
        resp = client.post("/api/gen/import", json={
            "session_id": sid, "project_id": 999999,
        }, cookies=admin_cookies)
        assert resp.status_code == 404
        assert "项目不存在" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_import_handles_db_null_fields(self, client, admin_cookies, db, sample_project):
        """DB 中可空字段为 NULL 时,fallback 到空串/默认优先级。"""
        sid = "db-nulls"
        record = db_models.GenSession(
            id=sid, filename="a.md", filenames=json.dumps(["a.md"]),
            status="completed",
        )
        db.add(record)
        await db.flush()
        db.add(db_models.GenTestCase(
            session_id=sid, test_case_id="TC-NULL",
            title="null-fallback",  # title 必填,非空才能入库
            module=None,
            preconditions=None, test_steps=None, expected_result=None,
            priority=None,
        ))
        await db.commit()
        pid = sample_project["id"]
        resp = client.post("/api/gen/import", json={
            "session_id": sid, "project_id": pid,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["imported_count"] == 1

    @pytest.mark.asyncio
    async def test_import_with_selected_ids_filters(self, client, admin_cookies, db, sample_project):
        """selected_ids 过滤后只导入指定用例。"""
        sid = "db-sel"
        await _make_db_session(db, sid, status="completed", tcs=[
            {"test_case_id": "TC-1", "title": "t1"},
            {"test_case_id": "TC-2", "title": "t2"},
            {"test_case_id": "TC-3", "title": "t3"},
        ])
        pid = sample_project["id"]
        resp = client.post("/api/gen/import", json={
            "session_id": sid, "project_id": pid,
            "selected_ids": ["TC-1", "TC-3"],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["imported_count"] == 2
        assert len(data["test_case_ids"]) == 2

    @pytest.mark.asyncio
    async def test_import_increments_imported_count(self, client, admin_cookies, db, sample_project):
        """每次导入都累加 imported_count。"""
        sid = "db-count"
        await _make_db_session(db, sid, status="completed", tcs=[
            {"test_case_id": "TC-1"},
        ])
        pid = sample_project["id"]
        resp = client.post("/api/gen/import", json={
            "session_id": sid, "project_id": pid,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        record_result = await db.execute(
            select(db_models.GenSession).where(db_models.GenSession.id == sid)
        )
        record = record_result.scalar_one_or_none()
        assert record.imported_count == 1

    @pytest.mark.asyncio
    async def test_import_backfills_project_id_when_null(self, client, admin_cookies, db, sample_project):
        """原 session 没绑 project 时,导入后回填 project_id。"""
        sid = "db-backfill"
        await _make_db_session(db, sid, status="completed", project_id=None, tcs=[
            {"test_case_id": "TC-1"},
        ])
        pid = sample_project["id"]
        resp = client.post("/api/gen/import", json={
            "session_id": sid, "project_id": pid,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        record_result = await db.execute(
            select(db_models.GenSession).where(db_models.GenSession.id == sid)
        )
        record = record_result.scalar_one_or_none()
        assert record.project_id == pid

    @pytest.mark.asyncio
    async def test_import_preserves_existing_project_id(self, client, admin_cookies, db, sample_project):
        """原 session 已绑 project 时,导入后保留原 project_id。"""
        sid = "db-keep"
        await _make_db_session(db, sid, status="completed",
                         project_id=sample_project["id"],
                         tcs=[{"test_case_id": "TC-1"}])
        other_proj = db_models.Project(
            name="other-proj", description="d", base_url="https://b.com",
            browser="chromium", headless=True,
        )
        db.add(other_proj)
        await db.commit()
        await db.refresh(other_proj)
        resp = client.post("/api/gen/import", json={
            "session_id": sid, "project_id": other_proj.id,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        record_result = await db.execute(
            select(db_models.GenSession).where(db_models.GenSession.id == sid)
        )
        record = record_result.scalar_one_or_none()
        assert record.project_id == sample_project["id"]
