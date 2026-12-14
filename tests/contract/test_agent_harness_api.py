"""092 Agent Harness API 契约。"""

from __future__ import annotations


def test_agent_profiles_and_session_flow(client, admin_cookies, tester_cookies, sample_project):
    pid = sample_project["id"]

    profiles = client.get("/api/agent/profiles", cookies=admin_cookies)
    assert profiles.status_code == 200, profiles.text
    names = {item["name"] for item in profiles.json()["items"]}
    assert {"ui-executor", "ui-healer"} <= names

    created = client.post(
        "/api/agent/sessions",
        json={
            "goal": "打开首页并检查标题",
            "project_id": pid,
            "profile_name": "ui-executor",
            "title": "契约会话",
            "auto_start": False,
        },
        cookies=admin_cookies,
    )
    assert created.status_code == 200, created.text
    session = created.json()
    sid = session["id"]
    assert session["status"] == "queued"
    assert session["project_id"] == pid

    detail = client.get(f"/api/agent/sessions/{sid}", cookies=admin_cookies)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["goal"] == "打开首页并检查标题"
    assert body["profile_name"] == "ui-executor"
    assert any(ev["type"] == "session_created" for ev in body["recent_events"])

    msg = client.post(
        f"/api/agent/sessions/{sid}/messages",
        json={"content": "先用 snapshot 看页面"},
        cookies=admin_cookies,
    )
    assert msg.status_code == 200, msg.text
    events = client.get(f"/api/agent/sessions/{sid}/events", cookies=admin_cookies).json()["items"]
    assert any(ev["type"] == "user_message" for ev in events)
    seqs = [ev["seq"] for ev in events]
    assert seqs == sorted(seqs)

    # 排队中的会话不能暂停
    paused = client.post(f"/api/agent/sessions/{sid}/pause", cookies=admin_cookies)
    assert paused.status_code == 409, paused.text

    # 非项目成员不可见
    forbidden = client.get(f"/api/agent/sessions/{sid}", cookies=tester_cookies)
    assert forbidden.status_code == 403, forbidden.text

    # 审批列表可按会话过滤
    approvals = client.get(f"/api/agent/approvals?session_id={sid}", cookies=admin_cookies)
    assert approvals.status_code == 200
    assert approvals.json()["items"] == []

    # 停止排队会话
    stopped = client.post(f"/api/agent/sessions/{sid}/stop", cookies=admin_cookies)
    assert stopped.status_code == 200, stopped.text
    stopped_detail = client.get(f"/api/agent/sessions/{sid}", cookies=admin_cookies).json()
    assert stopped_detail["status"] == "cancelled"
