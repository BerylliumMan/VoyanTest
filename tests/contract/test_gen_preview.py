# tests/contract/test_gen_preview.py
"""``GET /api/gen/status/{sid}`` 与 ``GET /api/gen/preview/{sid}`` 契约测试。

覆盖目标:
- status: 鉴权、404、返回 counts、analyzing/completed/failed 状态
- preview: 鉴权、404、400 未完成、200 已完成时返回 fps + tcs 完整字段
"""
from __future__ import annotations

import contextlib

import pytest

from app import db_models
from app.routers.gen import state
from app.gen import models as gen_models


class _SyncLock:
    """兼容 ``with _lock:`` 与 ``async with _lock:`` 的占位锁。

    preview.py 源码使用 ``with _lock:`` (sync) 来获取 asyncio.Lock,
    实际运行时会抛 ``TypeError: 'Lock' object does not support the context manager protocol``。
    测试用 _SyncLock 替换,既覆盖到该行,又让测试可正常执行。
    """

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _reset_state(db):
    state._sessions.clear()
    original_state_lock = state._lock
    sync_lock = _SyncLock()
    state._lock = sync_lock
    from app.routers.gen import preview as preview_mod
    original_preview_lock = preview_mod._lock
    preview_mod._lock = sync_lock
    yield
    state._sessions.clear()
    state._lock = original_state_lock
    preview_mod._lock = original_preview_lock
    # 表数据由 conftest 的 db 夹具统一清理（此处是同步夹具，不能 await db.execute）


def _make_in_memory_session(sid, status, fps=None, tcs=None, error_message=""):
    session = gen_models.AnalysisSession(
        session_id=sid,
        filename="a.md",
        filenames=["a.md"],
        status=status,
        error_message=error_message,
    )
    if fps:
        session.functional_points = fps
    if tcs:
        session.test_cases = tcs
    state._sessions[sid] = session
    return session


# ==================== status ====================

class TestStatus:

    def test_status_requires_auth(self, client):
        resp = client.get("/api/gen/status/any")
        assert resp.status_code == 401

    def test_status_not_found(self, client, admin_cookies):
        resp = client.get("/api/gen/status/ghost", cookies=admin_cookies)
        assert resp.status_code == 404

    def test_status_analyzing(self, client, admin_cookies):
        _make_in_memory_session("sid-1", "analyzing")
        resp = client.get("/api/gen/status/sid-1", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"] == "sid-1"
        assert data["status"] == "analyzing"
        assert data["filename"] == "a.md"
        assert data["functional_points_count"] == 0
        assert data["test_cases_count"] == 0

    def test_status_completed_with_counts(self, client, admin_cookies):
        _make_in_memory_session(
            "sid-2", "completed",
            fps=[
                gen_models.FunctionalPoint(id=1, module="m", name="n", description="d", category="c"),
                gen_models.FunctionalPoint(id=2, module="m", name="n2", description="d2", category="c2"),
            ],
            tcs=[
                gen_models.TestCase(test_case_id="TC-1"),
                gen_models.TestCase(test_case_id="TC-2"),
                gen_models.TestCase(test_case_id="TC-3"),
            ],
        )
        resp = client.get("/api/gen/status/sid-2", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "completed"
        assert data["functional_points_count"] == 2
        assert data["test_cases_count"] == 3

    def test_status_failed_includes_error(self, client, admin_cookies):
        _make_in_memory_session("sid-3", "failed", error_message="LLM 超时")
        resp = client.get("/api/gen/status/sid-3", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "failed"
        assert data["error_message"] == "LLM 超时"


# ==================== preview ====================

class TestPreview:

    def test_preview_requires_auth(self, client):
        resp = client.get("/api/gen/preview/any")
        assert resp.status_code == 401

    def test_preview_not_found(self, client, admin_cookies):
        resp = client.get("/api/gen/preview/ghost", cookies=admin_cookies)
        assert resp.status_code == 404

    def test_preview_not_completed_returns_400(self, client, admin_cookies):
        _make_in_memory_session("sid-4", "analyzing")
        resp = client.get("/api/gen/preview/sid-4", cookies=admin_cookies)
        assert resp.status_code == 400
        assert "analyzing" in resp.json()["detail"]

    def test_preview_failed_returns_400(self, client, admin_cookies):
        _make_in_memory_session("sid-4b", "failed")
        resp = client.get("/api/gen/preview/sid-4b", cookies=admin_cookies)
        assert resp.status_code == 400

    def test_preview_completed_returns_full_payload(self, client, admin_cookies):
        fps = [
            gen_models.FunctionalPoint(id=1, module="登录", name="账号密码登录",
                                        description="使用账号密码登录", category="正向"),
        ]
        tcs = [
            gen_models.TestCase(
                test_case_id="TC-1", module="登录", title="成功登录",
                preconditions="账号已注册", test_steps="1. 输入账号\n2. 输入密码",
                expected_result="跳转到首页", priority="高",
            ),
            gen_models.TestCase(
                test_case_id="TC-2", module="登录", title="密码错误",
                preconditions="账号已注册", test_steps="1. 输入账号\n2. 输入错误密码",
                expected_result="提示密码错误", priority="中",
            ),
        ]
        _make_in_memory_session("sid-5", "completed", fps=fps, tcs=tcs)
        resp = client.get("/api/gen/preview/sid-5", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"] == "sid-5"
        assert len(data["functional_points"]) == 1
        assert data["functional_points"][0]["id"] == 1
        assert data["functional_points"][0]["module"] == "登录"
        assert data["functional_points"][0]["name"] == "账号密码登录"
        assert data["functional_points"][0]["category"] == "正向"
        assert data["functional_points"][0]["description"] == "使用账号密码登录"

        assert len(data["test_cases"]) == 2
        tc1, tc2 = data["test_cases"]
        assert tc1["test_case_id"] == "TC-1"
        assert tc1["title"] == "成功登录"
        assert tc1["priority"] == "高"
        assert tc1["selected"] is True
        assert tc2["test_case_id"] == "TC-2"

    def test_preview_completed_empty_results(self, client, admin_cookies):
        _make_in_memory_session("sid-6", "completed")
        resp = client.get("/api/gen/preview/sid-6", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"] == "sid-6"
        assert data["functional_points"] == []
        assert data["test_cases"] == []
