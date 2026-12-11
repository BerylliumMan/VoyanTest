"""085 Harness 审批 API 契约（不启动浏览器）。"""
from __future__ import annotations

import time

from core.harness import approval as harness_approval
from core.harness.approval import ApprovalRequest
from core.harness.runner import HarnessRunner


def _make_case(client, cookies, project_id):
    resp = client.post("/api/testcases/", json={
        "project_id": project_id,
        "name": "Harness 审批契约用例",
        "case_kind": "ui",
        "steps": [
            {"step_order": 1, "description": "打开", "structured_step": {"action": "goto", "value": "https://example.com"}},
            {"step_order": 2, "description": "高风险点击",
             "structured_step": {"action": "click", "selector": "#go", "requires_approval": True}},
        ],
    }, cookies=cookies)
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def test_harness_approval_api(client, admin_cookies, tester_cookies, sample_project,
                              monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_APPROVAL_DIR", str(tmp_path))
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

    req = ApprovalRequest(run_id=run_id, node_id="step-2", order=2, action="click",
                          description="高风险点击", case_id=case["id"],
                          case_name=case["name"], project_id=pid)
    harness_approval._requests[run_id] = req
    try:
        listed = client.get("/api/harness/approvals", cookies=admin_cookies)
        assert listed.status_code == 200
        assert any(x["run_id"] == run_id for x in listed.json()["items"])

        got = client.get(f"/api/harness/runs/{run_id}/approval", cookies=admin_cookies)
        assert got.status_code == 200 and got.json()["order"] == 2
        assert client.get(f"/api/harness/runs/{run_id}/approval", cookies=tester_cookies).status_code == 404

        ok = client.post(f"/api/harness/runs/{run_id}/approve",
                         json={"approved": True, "comment": "同意"}, cookies=admin_cookies)
        assert ok.status_code == 200 and ok.json()["status"] == "approved"

        again = client.post(f"/api/harness/runs/{run_id}/approve",
                            json={"approved": True}, cookies=admin_cookies)
        assert again.status_code == 409
    finally:
        harness_approval.clear(run_id)
