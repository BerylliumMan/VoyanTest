"""097 Harness P1 契约：团队、固化回放、报告/分享、知识库。"""

from __future__ import annotations

import pytest


def _snap(url: str, title: str, body: str = "") -> str:
    return f"### Page\n- Page URL: {url}\n- Page Title: {title}\n{body}"


async def _seed_browser_events(db, sid: str) -> None:
    from app.services import agent_harness as harness_svc

    await harness_svc.append_event(
        db,
        sid,
        "tool_call",
        {"name": "browser_goto", "arguments": {"url": "http://127.0.0.1:8002/login"}},
    )
    await harness_svc.append_event(
        db,
        sid,
        "tool_result",
        {
            "name": "browser_goto",
            "ok": True,
            "summary": "已打开登录页",
            "data": {
                "snapshot": _snap(
                    "http://127.0.0.1:8002/login",
                    "VoyanTest",
                    '- textbox "用户名" [ref=e1]\n- textbox "密码" [ref=e2]\n- button "登录" [ref=e3]\n',
                )
            },
        },
    )
    await harness_svc.append_event(
        db,
        sid,
        "tool_call",
        {"name": "browser_fill", "arguments": {"target": "e1", "value": "admin"}},
    )
    await harness_svc.append_event(
        db,
        sid,
        "tool_result",
        {
            "name": "browser_fill",
            "ok": True,
            "data": {"snapshot": _snap("http://127.0.0.1:8002/login", "VoyanTest", '- textbox "用户名" [ref=e1]: admin\n')},
        },
    )
    await harness_svc.append_event(
        db,
        sid,
        "tool_call",
        {"name": "browser_fill", "arguments": {"target": "e2", "value": "Admin@2024"}},
    )
    await harness_svc.append_event(
        db,
        sid,
        "tool_result",
        {"name": "browser_fill", "ok": True, "data": {"snapshot": _snap("http://127.0.0.1:8002/login", "VoyanTest")}},
    )
    await harness_svc.append_event(
        db,
        sid,
        "tool_call",
        {"name": "browser_click", "arguments": {"target": "e3"}},
    )
    await harness_svc.append_event(
        db,
        sid,
        "tool_result",
        {
            "name": "browser_click",
            "ok": True,
            "data": {
                "snapshot": _snap(
                    "http://127.0.0.1:8002/dashboard",
                    "VoyanTest 工作台",
                    '- heading "工作台" [ref=e1]\n- text "欢迎回来" [ref=e2]\n',
                )
            },
        },
    )
    await harness_svc.append_event(db, sid, "session_finished", {"status": "completed", "summary": "登录成功并核对工作台"})


@pytest.mark.asyncio
async def test_solidify_report_share_knowledge_and_team(client, admin_cookies, tester_cookies, sample_project, db):
    from app import db_models
    from app.services import agent_harness as harness_svc

    pid = sample_project["id"]

    # 1) 创建会话并写入浏览器事件（不走 LLM）
    created = client.post(
        "/api/agent/sessions",
        json={"goal": "登录 VoyanTest 并核对工作台", "project_id": pid, "profile_name": "ui-executor", "title": "登录流程会话", "auto_start": False},
        cookies=admin_cookies,
    )
    assert created.status_code == 200, created.text
    sid = created.json()["id"]
    await _seed_browser_events(db, sid)
    row = await db.get(db_models.AgentSession, sid)
    row.status = "completed"
    row.final_result = "登录成功"
    await db.commit()

    # 2) 固化为 UI 用例（幂等更新）
    solid = client.post(f"/api/harness/sessions/{sid}/solidify", json={}, cookies=admin_cookies)
    assert solid.status_code == 200, solid.text
    data = solid.json()
    assert data["step_count"] == 4
    actions = [s["action"] for s in data["spec"]["steps"]]
    assert actions[0] == "goto" and "fill" in actions and actions[-1] == "click"
    assert any(a["type"] == "url_contains" for a in data["spec"]["assertions"])
    case_id = data["case_id"]
    again = client.post(f"/api/harness/sessions/{sid}/solidify", json={}, cookies=admin_cookies)
    assert again.status_code == 200, again.text
    assert again.json()["case_id"] == case_id and again.json()["updated"] is True

    case = await db.get(db_models.TestCase, case_id)
    assert case is not None
    assert case.compiled_script and case.compiled_script_meta.get("solidified_from_session") == sid
    # 第二次固化时 snapshot 的标题/URL 已变为工作台，断言应更新
    assert "工作台" in case.compiled_script or "dashboard" in case.compiled_script

    # 3) 报告 HTML / PDF
    html = client.get(f"/api/harness/sessions/{sid}/report", cookies=admin_cookies)
    assert html.status_code == 200, html.text
    assert "登录成功并核对工作台" in html.text
    assert "登录流程会话" in html.text
    pdf = client.get(f"/api/harness/sessions/{sid}/report?format=pdf", cookies=admin_cookies)
    assert pdf.status_code == 200, pdf.text[:300]
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content[:5] == b"%PDF-"
    # 非项目成员不可见
    assert client.get(f"/api/harness/sessions/{sid}/report", cookies=tester_cookies).status_code == 403

    # 4) 只读分享（免登录）
    share = client.post(f"/api/harness/sessions/{sid}/share", cookies=admin_cookies)
    assert share.status_code == 200, share.text
    token = share.json()["token"]
    client.cookies.clear()
    public = client.get(f"/api/harness/share/{token}")
    assert public.status_code == 200, public.text
    assert "登录成功并核对工作台" in public.text
    public_pdf = client.get(f"/api/harness/share/{token}/pdf")
    assert public_pdf.status_code == 200 and public_pdf.content[:5] == b"%PDF-"
    assert client.get("/api/harness/share/not-a-token").status_code == 404

    # 5) 知识库 CRUD + 项目权限
    from app.auth import hash_password

    admin_cookies2 = client.post("/api/auth/login", json={"username": "admin", "password": "Admin@2024"}).cookies
    created_k = client.post(
        "/api/harness/knowledge",
        json={"project_id": pid, "title": "登录流程要点", "content": "admin/Admin@2024 登录后进入 /dashboard；登录页按钮文案为‘登录’。", "tags": "login,ui"},
        cookies=admin_cookies2,
    )
    assert created_k.status_code == 200, created_k.text
    kid = created_k.json()["id"]
    listed = client.get(f"/api/harness/knowledge?project_id={pid}&keyword=登录", cookies=admin_cookies2)
    assert listed.status_code == 200, listed.text
    assert any(item["id"] == kid for item in listed.json()["items"])
    # 无关测试员看不到项目知识
    issue = client.get(f"/api/harness/knowledge?project_id={pid}", cookies=tester_cookies)
    assert issue.status_code == 403, issue.text
    deleted = client.delete(f"/api/harness/knowledge/{kid}", cookies=admin_cookies2)
    assert deleted.status_code == 200

    # 6) 协作团队：创建（不自动启动）、列表、报告、分享、取消
    team = client.post(
        "/api/harness/teams",
        json={"goal": "对 046-UI-verify 做一次登录流程回归并输出报告", "project_id": pid, "title": "协作验收", "auto_start": False},
        cookies=admin_cookies2,
    )
    assert team.status_code == 200, team.text
    team_body = team.json()
    tid = team_body["id"]
    assert team_body["status"] == "queued"
    assert team_body["worker_profile_name"] == "test-engineer"
    listed_teams = client.get(f"/api/harness/teams?project_id={pid}", cookies=admin_cookies2)
    assert listed_teams.status_code == 200 and any(t["id"] == tid for t in listed_teams.json()["items"])
    # 团队报告与分享
    t_html = client.get(f"/api/harness/teams/{tid}/report", cookies=admin_cookies2)
    assert t_html.status_code == 200, t_html.text
    assert "协作验收" in t_html.text
    t_share = client.post(f"/api/harness/teams/{tid}/share", cookies=admin_cookies2)
    assert t_share.status_code == 200, t_share.text
    pub_team = client.get(f"/api/harness/share/{t_share.json()['token']}")
    assert pub_team.status_code == 200, pub_team.text
    # 测试员无项目权限
    assert client.get(f"/api/harness/teams/{tid}", cookies=tester_cookies).status_code == 403
    cancelled = client.post(f"/api/harness/teams/{tid}/cancel", cookies=admin_cookies2)
    assert cancelled.status_code == 200, cancelled.text
