"""080 调试器 API 契约（不真正启动浏览器）。"""

from __future__ import annotations

import pytest

from core.debug_session import DebugSession


def _make_case(client, cookies, project_id):
    resp = client.post("/api/testcases/", json={
        "project_id": project_id,
        "name": "调试契约用例",
        "case_kind": "ui",
        "steps": [
            {"step_order": 1, "description": "打开首页", "structured_step": {"action": "goto", "value": "https://example.com"}},
            {"step_order": 2, "description": "点击按钮", "structured_step": {"action": "click", "target_name": "提交"}},
        ],
    }, cookies=cookies)
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def test_debug_session_api(client, admin_cookies, tester_cookies, sample_project, monkeypatch):
    pid = sample_project["id"]
    case = _make_case(client, admin_cookies, pid)

    async def _noop(self):
        self.state = "READY"

    monkeypatch.setattr(DebugSession, "run", _noop)

    created = client.post("/api/debug/sessions", json={"case_id": case["id"]}, cookies=admin_cookies)
    assert created.status_code == 200, created.text
    body = created.json()
    sid = body["session_id"]
    assert len(body["steps"]) == 2 and body["steps"][0]["action"] == "goto"

    got = client.get(f"/api/debug/sessions/{sid}", cookies=admin_cookies)
    assert got.status_code == 200

    bad = client.post(f"/api/debug/sessions/{sid}/command", json={"cmd": "jump"}, cookies=admin_cookies)
    assert bad.status_code == 422

    ok = client.post(f"/api/debug/sessions/{sid}/command", json={"cmd": "next"}, cookies=admin_cookies)
    assert ok.status_code == 200

    forbidden = client.get(f"/api/debug/sessions/{sid}", cookies=tester_cookies)
    assert forbidden.status_code == 404

    assert client.delete(f"/api/debug/sessions/{sid}", cookies=admin_cookies).status_code == 200
