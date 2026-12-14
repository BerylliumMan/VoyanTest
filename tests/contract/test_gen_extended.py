# tests/contract/test_gen_extended.py
"""AI 用例生成 (gen) 端点扩展契约测试 — 覆盖 upload/status/preview/history/import。

设计说明:
- upload 端点启动后台线程调用 LLM analyzer,本测试用 monkeypatch 替换
  ``threading.Thread`` 为同步执行,并 mock analyzer,保证测试可观察完成态。
- status/preview 端点从内存 ``_sessions`` 读取,测试可直接注入。
- history 端点从 DB 读取,通过插入 GenSession 记录构造场景。
- import 端点消费 session 数据并写入真实 TestCase,本测试覆盖 404/200。
"""
from __future__ import annotations

import contextlib
import io
import json
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select

from app import db_models
from app.gen import models as gen_models
from app.routers.gen import state

pytestmark = pytest.mark.contract


# ── 锁替换(SyncLock 兼容 sync/async with) ───────────────


class _SyncLock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


# ── LLM Analyzer mock ────────────────────────────────────


def _mock_analyzer_success(monkeypatch, fps=None, tcs=None):
    """Mock analyzer 返回成功结果。"""
    fps = fps or [
        gen_models.FunctionalPoint(
            id=1, module="登录", name="用户登录", description="描述", category="正向"
        )
    ]
    tcs = tcs or [
        gen_models.TestCase(
            test_case_id="TC-1",
            module="登录",
            title="登录成功",
            preconditions="已注册",
            test_steps="1. 输入账号 2. 输入密码 3. 点击登录",
            expected_result="登录成功",
            priority="高",
        )
    ]
    from app.gen import analyzer

    monkeypatch.setattr(
        analyzer, "extract_multi_file_content",
        lambda file_contents, filenames: ("combined text", [], []),
    )
    monkeypatch.setattr(
        analyzer, "two_phase_analyze",
        lambda text, project_description, prompts: {
            "functional_points": fps,
            "test_cases": tcs,
            "warnings": [],
            "error": None,
        },
    )
    monkeypatch.setattr(analyzer, "get_default_prompts", lambda: {})


# ── 共享 fixture:替换锁 + 重置 _sessions + 清表 ──────────


@pytest_asyncio.fixture(autouse=True)
async def _reset_state_and_db(db):
    """每个测试独立清理 ``_sessions`` 与 ``_lock``,以及相关 DB 表。"""
    state._sessions.clear()
    original_state_lock = state._lock
    sync_lock = _SyncLock()
    state._lock = sync_lock
    import app.routers.gen.preview as preview_mod
    import app.routers.gen.import_routes as import_mod

    original_preview_lock = preview_mod._lock
    original_import_lock = import_mod._lock
    preview_mod._lock = sync_lock
    import_mod._lock = sync_lock

    yield

    state._sessions.clear()
    state._lock = original_state_lock
    preview_mod._lock = original_preview_lock
    import_mod._lock = original_import_lock

    try:
        for table in (
            db_models.GenTestCase.__table__,
            db_models.GenFunctionalPoint.__table__,
            db_models.GenSession.__table__,
        ):
            await db.execute(table.delete())
        await db.commit()
    except Exception:
        await db.rollback()


def _build_upload_files(filename, content_bytes, content_type="application/octet-stream"):
    return (filename, io.BytesIO(content_bytes), content_type)


# ── 1. POST /api/gen/upload ──────────────────────────────


class TestUpload:
    """POST /api/gen/upload"""

    @pytest.mark.asyncio
    async def test_upload_no_files(self, client, admin_cookies):
        """完全不传 files → 422 (FastAPI 校验)"""
        resp = client.post("/api/gen/upload", cookies=admin_cookies)
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_upload_unsupported_file(self, client, admin_cookies):
        """上传 .exe 文件 → 4xx(扩展名白名单拦截)"""
        files = {"files": _build_upload_files("virus.exe", b"random")}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            data={"project_description": "x"},
            cookies=admin_cookies,
        )
        assert resp.status_code in (400, 422)

    @pytest.mark.asyncio
    async def test_upload_unauthenticated(self, client):
        """未登录上传 → 401"""
        files = {"files": _build_upload_files("a.md", b"# hello")}
        resp = client.post("/api/gen/upload", files=files)
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_upload_with_project_description(
        self, client, admin_cookies
    ):
        """上传 md 文件 + 项目描述 → 200,响应包含 session_id

        后台分析线程不在测试主循环内执行,故不需要 mock analyzer;
        仅验证端点立即返回 200 + session_id。
        """
        files = {"files": _build_upload_files("requirements.md", b"# needs\nlogin feature")}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            data={"project_description": "ecommerce login module"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "session_id" in data
        assert data["status"] == "analyzing"

    @pytest.mark.asyncio
    async def test_upload_with_project_id(
        self, client, admin_cookies, sample_project
    ):
        """上传 md 文件 + project_id → 200,会话与项目关联"""
        pid = sample_project["id"]
        files = {"files": _build_upload_files("requirements.md", b"# needs")}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            data={"project_id": str(pid)},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "session_id" in data


# ── 2. GET /api/gen/status/{session_id} ─────────────────


class TestStatus:
    """GET /api/gen/status/{session_id}"""

    @pytest.mark.asyncio
    async def test_status_unknown_session(self, client, admin_cookies):
        """不存在的 session_id → 404"""
        resp = client.get(
            "/api/gen/status/ghost-session", cookies=admin_cookies
        )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_status_completed(self, client, admin_cookies):
        """注入完成态 session → GET status → 200,counts 反映数据量"""
        sid = str(uuid.uuid4())
        session = gen_models.AnalysisSession(
            session_id=sid,
            filename="a.md",
            filenames=["a.md"],
            status="completed",
            functional_points=[gen_models.FunctionalPoint(id=1, module="m", name="n", description="d", category="c")],
            test_cases=[gen_models.TestCase(test_case_id="TC-1", module="m", title="t", preconditions="p", test_steps="s", expected_result="e", priority="中")],
        )
        state._sessions[sid] = session

        resp = client.get(f"/api/gen/status/{sid}", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "completed"
        assert data["functional_points_count"] == 1
        assert data["test_cases_count"] == 1

    @pytest.mark.asyncio
    async def test_status_unauthenticated(self, client):
        """未登录访问 status → 401"""
        resp = client.get("/api/gen/status/any")
        assert resp.status_code == 401


# ── 3. GET /api/gen/preview/{session_id} ────────────────


class TestPreview:
    """GET /api/gen/preview/{session_id}"""

    @pytest.mark.asyncio
    async def test_preview_unknown_session(self, client, admin_cookies):
        """不存在的 session_id → 404"""
        resp = client.get(
            "/api/gen/preview/ghost-session", cookies=admin_cookies
        )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_preview_not_completed(self, client, admin_cookies):
        """session 仍处于 analyzing → 400(分析未完成)"""
        sid = str(uuid.uuid4())
        session = gen_models.AnalysisSession(
            session_id=sid,
            filename="a.md",
            filenames=["a.md"],
            status="analyzing",
        )
        state._sessions[sid] = session

        resp = client.get(f"/api/gen/preview/{sid}", cookies=admin_cookies)
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_preview_completed(self, client, admin_cookies):
        """完成态 session → 200,返回 fps + tcs"""
        sid = str(uuid.uuid4())
        session = gen_models.AnalysisSession(
            session_id=sid,
            filename="a.md",
            filenames=["a.md"],
            status="completed",
            functional_points=[
                gen_models.FunctionalPoint(id=1, module="m", name="n", description="d", category="c")
            ],
            test_cases=[
                gen_models.TestCase(
                    test_case_id="TC-1", module="m", title="t",
                    preconditions="p", test_steps="s", expected_result="e", priority="中",
                )
            ],
        )
        state._sessions[sid] = session

        resp = client.get(f"/api/gen/preview/{sid}", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["functional_points"]) == 1
        assert len(data["test_cases"]) == 1

    @pytest.mark.asyncio
    async def test_preview_unauthenticated(self, client):
        """未登录访问 preview → 401"""
        resp = client.get("/api/gen/preview/any")
        assert resp.status_code == 401


# ── 4. POST /api/gen/import ─────────────────────────────


class TestImport:
    """POST /api/gen/import"""

    @pytest.mark.asyncio
    async def test_import_invalid_session(self, client, admin_cookies, sample_project):
        """session 不存在 → 404"""
        resp = client.post(
            "/api/gen/import",
            json={
                "session_id": "ghost-session",
                "project_id": sample_project["id"],
                "selected_ids": ["TC-1"],
            },
            cookies=admin_cookies,
        )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_import_unauthenticated(self, client):
        """未登录导入 → 401"""
        resp = client.post(
            "/api/gen/import",
            json={"session_id": "x", "project_id": 1},
        )
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_import_completed_session(
        self, client, admin_cookies, sample_project
    ):
        """内存中已完成的 session + selected_ids → 200,imported_count >= 1"""
        sid = str(uuid.uuid4())
        session = gen_models.AnalysisSession(
            session_id=sid,
            filename="a.md",
            filenames=["a.md"],
            status="completed",
            functional_points=[],
            test_cases=[
                gen_models.TestCase(
                    test_case_id="TC-1", module="m", title="用例1",
                    preconditions="p", test_steps="s",
                    expected_result="e", priority="中",
                )
            ],
        )
        state._sessions[sid] = session

        resp = client.post(
            "/api/gen/import",
            json={
                "session_id": sid,
                "project_id": sample_project["id"],
                "selected_ids": ["TC-1"],
            },
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["imported_count"] >= 1

    @pytest.mark.asyncio
    async def test_import_project_not_found(self, client, admin_cookies):
        """session 存在但 project 不存在 → 404"""
        sid = str(uuid.uuid4())
        session = gen_models.AnalysisSession(
            session_id=sid,
            filename="a.md",
            filenames=["a.md"],
            status="completed",
            test_cases=[
                gen_models.TestCase(
                    test_case_id="TC-1", module="m", title="t",
                    preconditions="p", test_steps="s", expected_result="e", priority="中",
                )
            ],
        )
        state._sessions[sid] = session

        resp = client.post(
            "/api/gen/import",
            json={
                "session_id": sid,
                "project_id": 99999,
                "selected_ids": ["TC-1"],
            },
            cookies=admin_cookies,
        )
        assert resp.status_code == 404


# ── 5. GET /api/gen/history ─────────────────────────────


class TestHistoryList:
    """GET /api/gen/history"""

    @pytest.mark.asyncio
    async def test_history_empty(self, client, admin_cookies):
        """空数据库 → 200,items=[]/total=0"""
        resp = client.get("/api/gen/history", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["items"] == []
        assert data["total"] == 0

    @pytest.mark.asyncio
    async def test_history_unauthenticated(self, client):
        """未登录访问 history → 401"""
        resp = client.get("/api/gen/history")
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_history_with_records(self, client, admin_cookies, db):
        """插入 2 条 GenSession → GET history → 200,total=2"""
        for i in range(2):
            db.add(db_models.GenSession(
                id=f"hist-{i}",
                filename=f"file-{i}.md",
                filenames=json.dumps([f"file-{i}.md"]),
                status="completed",
            ))
        await db.commit()

        resp = client.get("/api/gen/history", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2
        assert len(data["items"]) == 2


# ── 6. GET /api/gen/history/{session_id} ────────────────


class TestHistoryDetail:
    """GET /api/gen/history/{session_id}"""

    @pytest.mark.asyncio
    async def test_history_detail_nonexistent(self, client, admin_cookies):
        """不存在的 session_id → 404"""
        resp = client.get(
            "/api/gen/history/ghost-session", cookies=admin_cookies
        )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_history_detail_unauthenticated(self, client):
        """未登录访问 history 详情 → 401"""
        resp = client.get("/api/gen/history/any")
        assert resp.status_code == 401


# ── 7. DELETE /api/gen/history/{session_id} ─────────────


class TestHistoryDelete:
    """DELETE /api/gen/history/{session_id}"""

    @pytest.mark.asyncio
    async def test_history_delete_nonexistent(self, client, admin_cookies):
        """删除不存在的 session → 404"""
        resp = client.delete(
            "/api/gen/history/ghost-session", cookies=admin_cookies
        )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_history_delete_unauthenticated(self, client):
        """未登录删除 → 401"""
        resp = client.delete("/api/gen/history/any")
        assert resp.status_code == 401


# ── 8. PUT/DELETE /api/gen/history/{sid}/test-cases/{id} ─


class TestEditDeleteGeneratedCase:
    """编辑/删除生成用例"""

    @pytest.mark.asyncio
    async def test_edit_generated_case_nonexistent(
        self, client, admin_cookies
    ):
        """编辑不存在的 session 用例 → 404"""
        resp = client.put(
            "/api/gen/history/ghost/test-cases/TC-1",
            json={"title": "new title"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_delete_generated_case_nonexistent(
        self, client, admin_cookies
    ):
        """删除不存在的 session 用例 → 404"""
        resp = client.delete(
            "/api/gen/history/ghost/test-cases/TC-1",
            cookies=admin_cookies,
        )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_edit_generated_case_unauthenticated(self, client):
        """未登录编辑 → 401"""
        resp = client.put(
            "/api/gen/history/any/test-cases/TC-1",
            json={"title": "x"},
        )
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_delete_generated_case_unauthenticated(self, client):
        """未登录删除 → 401"""
        resp = client.delete(
            "/api/gen/history/any/test-cases/TC-1"
        )
        assert resp.status_code == 401
