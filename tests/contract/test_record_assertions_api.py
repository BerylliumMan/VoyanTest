"""053：录制断言 API 契约（无真实浏览器，只验证校验与会话查找）。"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.contract


@pytest.fixture(autouse=True)
def _mark_db_ready(db):
    import app.database as db_mod

    previous = db_mod.AsyncSessionLocal
    wrapper = db_mod._LazySessionMaker()
    wrapper.configure(previous)
    db_mod.AsyncSessionLocal = wrapper
    yield
    db_mod.AsyncSessionLocal = previous


def test_assertion_requires_expected(client, admin_cookies):
    resp = client.post(
        "/api/recordings/not-exist/assertions",
        json={"assertion_type": "text", "expected": "  "},
        cookies=admin_cookies,
    )
    assert resp.status_code == 400
    assert "不能为空" in resp.json()["detail"]


def test_assertion_unknown_session(client, admin_cookies):
    resp = client.post(
        "/api/recordings/not-exist/assertions",
        json={"assertion_type": "text", "expected": "欢迎"},
        cookies=admin_cookies,
    )
    assert resp.status_code in (401, 404)


def test_assertion_rejects_bad_type(client, admin_cookies):
    resp = client.post(
        "/api/recordings/not-exist/assertions",
        json={"assertion_type": "weird", "expected": "欢迎"},
        cookies=admin_cookies,
    )
    assert resp.status_code == 400
