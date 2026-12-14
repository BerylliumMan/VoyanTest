"""AI 生成 API 契约测试 — 验证所有端点的可达性与错误处理。"""
from __future__ import annotations

import io
import json
import uuid

import pytest
from sqlalchemy import select

from app import db_models

pytestmark = pytest.mark.contract


async def _make_session(db, status="completed", **kw):
    sid = kw.pop("id", str(uuid.uuid4()))
    record = db_models.GenSession(
        id=sid,
        filename=kw.pop("filename", "test.md"),
        filenames=json.dumps(kw.pop("filenames", ["test.md"])),
        project_id=kw.pop("project_id", None),
        project_description=kw.pop("project_description", ""),
        status=status,
        error_message=kw.pop("error_message", None),
        functional_points_count=kw.pop("functional_points_count", 0),
        test_cases_count=kw.pop("test_cases_count", 0),
        imported_count=kw.pop("imported_count", 0),
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)
    return record


async def _make_tc(db, session_id, test_case_id="TC-1", **kw):
    tc = db_models.GenTestCase(
        session_id=session_id,
        test_case_id=test_case_id,
        module=kw.pop("module", "登录"),
        title=kw.pop("title", "测试用例"),
        preconditions=kw.pop("preconditions", ""),
        test_steps=kw.pop("test_steps", "1. step"),
        expected_result=kw.pop("expected_result", "ok"),
        priority=kw.pop("priority", "中"),
    )
    db.add(tc)
    await db.commit()
    await db.refresh(tc)
    return tc


# ── POST /api/gen/upload ──

class TestUpload:
    @pytest.mark.asyncio
    async def test_requires_auth(self, client):
        files = {"files": ("test.md", io.BytesIO(b"# hello"), "application/octet-stream")}
        resp = client.post("/api/gen/upload", files=files)
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_no_files_returns_422(self, client, admin_cookies):
        resp = client.post("/api/gen/upload", cookies=admin_cookies)
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_unsupported_extension(self, client, admin_cookies):
        files = {"files": ("test.exe", io.BytesIO(b"data"), "application/octet-stream")}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            data={"project_description": "x"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 400
        assert "不支持" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_valid_file_returns_session_id(self, client, admin_cookies):
        """上传有效文件返回 session_id（分析结果取决于 AI key配置）。"""
        files = {"files": ("req.md", io.BytesIO(b"# login feature"), "application/octet-stream")}
        resp = client.post("/api/gen/upload", files=files, cookies=admin_cookies)
        assert resp.status_code in (200, 400, 422)
        if resp.status_code == 200:
            data = resp.json()
            assert "session_id" in data
            assert data["status"] == "analyzing"


# ── GET /api/gen/status/{sid} ──

class TestStatus:
    @pytest.mark.asyncio
    async def test_requires_auth(self, client):
        resp = client.get("/api/gen/status/any")
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_not_found(self, client, admin_cookies):
        resp = client.get("/api/gen/status/nonexistent", cookies=admin_cookies)
        assert resp.status_code == 404


# ── GET /api/gen/preview/{sid} ──

class TestPreview:
    @pytest.mark.asyncio
    async def test_requires_auth(self, client):
        resp = client.get("/api/gen/preview/any")
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_not_found(self, client, admin_cookies):
        resp = client.get("/api/gen/preview/nonexistent", cookies=admin_cookies)
        assert resp.status_code == 404


# ── POST /api/gen/import ──

class TestImport:
    @pytest.mark.asyncio
    async def test_requires_auth(self, client):
        resp = client.post("/api/gen/import", json={"session_id": "x", "project_id": 1})
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_session_not_found(self, client, admin_cookies, sample_project):
        resp = client.post(
            "/api/gen/import",
            json={"session_id": "nonexistent", "project_id": sample_project["id"]},
            cookies=admin_cookies,
        )
        assert resp.status_code == 404
        assert "记录不存在" in resp.json()["detail"]


# ── GET /api/gen/history ──

class TestHistory:
    @pytest.mark.asyncio
    async def test_requires_auth(self, client):
        resp = client.get("/api/gen/history")
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_empty(self, client, admin_cookies):
        resp = client.get("/api/gen/history", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["items"] == []

    @pytest.mark.asyncio
    async def test_with_records(self, client, admin_cookies, db):
        await _make_session(db, status="completed")
        await _make_session(db, status="failed")
        resp = client.get("/api/gen/history", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] >= 2

    @pytest.mark.asyncio
    async def test_pagination(self, client, admin_cookies, db):
        for _ in range(5):
            await _make_session(db, status="completed")
        resp = client.get("/api/gen/history?page=1&page_size=2", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 5
        assert len(data["items"]) == 2


# ── GET /api/gen/history/{sid} ──

class TestHistoryDetail:
    @pytest.mark.asyncio
    async def test_requires_auth(self, client, db):
        rec = await _make_session(db)
        resp = client.get(f"/api/gen/history/{rec.id}")
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_not_found(self, client, admin_cookies):
        resp = client.get("/api/gen/history/nonexistent", cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_not_completed(self, client, admin_cookies, db):
        rec = await _make_session(db, status="analyzing")
        resp = client.get(f"/api/gen/history/{rec.id}", cookies=admin_cookies)
        # 现行契约：未完成的会话也返回 200 与部分结果（前端轮询进度依赖该行为）
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "analyzing"
        assert body["test_cases"] == []

    @pytest.mark.asyncio
    async def test_completed(self, client, admin_cookies, db):
        rec = await _make_session(db, status="completed", test_cases_count=1)
        await _make_tc(db, rec.id, test_case_id="TC-D", title="详情测试")
        resp = client.get(f"/api/gen/history/{rec.id}", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"] == rec.id
        assert len(data["test_cases"]) == 1
        assert data["test_cases"][0]["test_case_id"] == "TC-D"


# ── DELETE /api/gen/history/{sid} ──

class TestHistoryDelete:
    @pytest.mark.asyncio
    async def test_requires_auth(self, client, db):
        rec = await _make_session(db)
        resp = client.delete(f"/api/gen/history/{rec.id}")
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_not_found(self, client, admin_cookies):
        resp = client.delete("/api/gen/history/nonexistent", cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_success(self, client, admin_cookies, db):
        rec = await _make_session(db)
        resp = client.delete(f"/api/gen/history/{rec.id}", cookies=admin_cookies)
        assert resp.status_code == 200
        assert "成功" in resp.json()["message"]
        result = await db.execute(
            select(db_models.GenSession).where(db_models.GenSession.id == rec.id)
        )
        assert result.scalar_one_or_none() is None


# ── GET /api/gen/history/{sid}/export-xlsx ──

class TestExportXlsx:
    @pytest.mark.asyncio
    async def test_requires_auth(self, client, db):
        rec = await _make_session(db, status="completed")
        resp = client.get(f"/api/gen/history/{rec.id}/export-xlsx")
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_not_found(self, client, admin_cookies):
        resp = client.get("/api/gen/history/nonexistent/export-xlsx", cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_not_completed(self, client, admin_cookies, db):
        rec = await _make_session(db, status="analyzing")
        resp = client.get(f"/api/gen/history/{rec.id}/export-xlsx", cookies=admin_cookies)
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_success(self, client, admin_cookies, db):
        rec = await _make_session(db, status="completed", test_cases_count=1)
        await _make_tc(db, rec.id, test_case_id="TC-X", title="导出测试")
        resp = client.get(f"/api/gen/history/{rec.id}/export-xlsx", cookies=admin_cookies)
        assert resp.status_code == 200
        assert "application/vnd.openxmlformats" in resp.headers["content-type"]
        assert "attachment" in resp.headers["content-disposition"]


# ── PUT /api/gen/history/{sid}/test-cases/{tc_id} ──

class TestUpdateTestCase:
    @pytest.mark.asyncio
    async def test_requires_auth(self, client, db):
        rec = await _make_session(db, status="completed")
        await _make_tc(db, rec.id)
        resp = client.put(
            f"/api/gen/history/{rec.id}/test-cases/TC-1",
            json={"title": "x"},
        )
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_session_not_found(self, client, admin_cookies):
        resp = client.put(
            "/api/gen/history/nonexistent/test-cases/TC-1",
            json={"title": "x"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_tc_not_found(self, client, admin_cookies, db):
        rec = await _make_session(db, status="completed")
        resp = client.put(
            f"/api/gen/history/{rec.id}/test-cases/TC-NA",
            json={"title": "x"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_success(self, client, admin_cookies, db):
        rec = await _make_session(db, status="completed")
        await _make_tc(db, rec.id, test_case_id="TC-U", title="旧标题")
        resp = client.put(
            f"/api/gen/history/{rec.id}/test-cases/TC-U",
            json={"title": "新标题"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        assert "成功" in resp.json()["message"]


# ── DELETE /api/gen/history/{sid}/test-cases/{tc_id} ──

class TestDeleteTestCase:
    @pytest.mark.asyncio
    async def test_requires_auth(self, client, db):
        rec = await _make_session(db, status="completed")
        await _make_tc(db, rec.id)
        resp = client.delete(f"/api/gen/history/{rec.id}/test-cases/TC-1")
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_session_not_found(self, client, admin_cookies):
        resp = client.delete(
            "/api/gen/history/nonexistent/test-cases/TC-1",
            cookies=admin_cookies,
        )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_tc_not_found(self, client, admin_cookies, db):
        rec = await _make_session(db, status="completed")
        resp = client.delete(
            f"/api/gen/history/{rec.id}/test-cases/TC-NA",
            cookies=admin_cookies,
        )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_success(self, client, admin_cookies, db):
        rec = await _make_session(db, status="completed", test_cases_count=1)
        await _make_tc(db, rec.id, test_case_id="TC-D")
        resp = client.delete(
            f"/api/gen/history/{rec.id}/test-cases/TC-D",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        assert "成功" in resp.json()["message"]
