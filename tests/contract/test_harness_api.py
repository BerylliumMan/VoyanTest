"""083 Harness API 契约（monkeypatch 执行器，不启动浏览器）。"""
from __future__ import annotations

import time

from core.harness.runner import HarnessRunner


def _make_case(client, cookies, project_id):
    resp = client.post("/api/testcases/", json={
        "project_id": project_id,
        "name": "Harness 契约用例",
        "case_kind": "ui",
        "steps": [
            {"step_order": 1, "description": "打开", "structured_step": {"action": "goto", "value": "https://example.com"}},
            {"step_order": 2, "description": "点击", "structured_step": {"action": "click", "selector": "#go"}},
        ],
    }, cookies=cookies)
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def test_harness_run_api(client, admin_cookies, tester_cookies, sample_project, monkeypatch):
    pid = sample_project["id"]
    case = _make_case(client, admin_cookies, pid)

    async def _fake_run(self, *, resume=False):
        for node in self.graph.nodes:
            node.status = "DONE"
        self.context.status = "FINISHED"
        return self.summary()

    monkeypatch.setattr(HarnessRunner, "run", _fake_run)

    created = client.post("/api/harness/runs", json={"case_id": case["id"]}, cookies=admin_cookies)
    assert created.status_code == 200, created.text
    run_id = created.json()["run_id"]
    assert created.json()["steps_total"] == 2

    status = "PENDING"
    for _ in range(20):
        got = client.get(f"/api/harness/runs/{run_id}", cookies=admin_cookies)
        assert got.status_code == 200, got.text
        status = got.json()["status"]
        if status == "FINISHED":
            break
        time.sleep(0.05)
    assert status == "FINISHED"

    trace = client.get(f"/api/harness/runs/{run_id}/trace", cookies=admin_cookies)
    assert trace.status_code == 200 and "events" in trace.json()

    forbidden = client.get(f"/api/harness/runs/{run_id}", cookies=tester_cookies)
    assert forbidden.status_code == 404

    tools = client.get("/api/harness/tools", cookies=admin_cookies)
    assert tools.status_code == 200 and any(x["name"] == "click" for x in tools.json()["items"])
