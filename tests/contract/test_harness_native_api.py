"""098 Harness 原生 REST API 契约：总览/洞察/变更/报告/设置/审批权限/分享。"""

from __future__ import annotations

import pytest

from app import db_models
from app.auth import hash_password
from app.services import harness_insights


async def _member(db, project_id: int, username: str = "native_member"):
    row = db_models.User(
        username=username,
        password_hash=hash_password("Member@2024"),
        role="tester",
        status="active",
        must_change_password=False,
        project_ids=[project_id],
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    await db.commit()  # 结束读事务，避免后续 HTTP 会话写入被 SQLite 锁住
    return row


def _login(client, username: str, password: str):
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.cookies


def _create_session(client, cookies, *, project_id=None, surface="tasks", goal="契约会话", context=None, auto_start=False):
    payload = {
        "goal": goal,
        "profile_name": "ui-executor",
        "title": f"{surface} 会话",
        "surface": surface,
        "auto_start": auto_start,
    }
    if project_id is not None:
        payload["project_id"] = project_id
    if context is not None:
        payload["context"] = context
    resp = client.post("/api/agent/sessions", json=payload, cookies=cookies)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _approval(db, session_id: str, tool_name: str = "case_update", arguments=None) -> db_models.AgentApproval:
    row = db_models.AgentApproval(
        session_id=session_id,
        event_seq=0,
        tool_name=tool_name,
        arguments=arguments or {"case_id": 1},
        status="pending",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


def _no_llm(monkeypatch):
    async def _raise(*args, **kwargs):
        from app.services.llm_json import LLMUnavailable

        raise LLMUnavailable("契约测试未配置模型")

    monkeypatch.setattr(harness_insights, "call_json", _raise)


@pytest.mark.asyncio
async def test_overview_insights_changes_and_project_permissions(
    client, admin_cookies, tester_cookies, sample_project, sample_module, sample_testcase,
    admin_user, db, monkeypatch,
):
    from app.services.harness_changes import record_change

    pid = sample_project["id"]
    case_id = sample_testcase["id"]
    p2 = client.post(
        "/api/projects/", json={"name": "另一项目", "base_url": "https://p2.example"}, cookies=admin_cookies
    )
    assert p2.status_code == 200, p2.text
    p2id = p2.json()["id"]
    await _member(db, pid)
    member_cookies = _login(client, "native_member", "Member@2024")

    # 会话：p1 running；p2 queued；settings queued（无项目）
    s1 = _create_session(client, admin_cookies, project_id=pid, surface="assets", context={"project_id": pid, "tab": "ui"})
    row = await db.get(db_models.AgentSession, s1["id"])
    row.status = "running"
    await db.commit()
    s2 = _create_session(client, admin_cookies, project_id=p2id, surface="reports")
    s3 = _create_session(client, admin_cookies, project_id=None, surface="settings", goal="查看设置")

    ap1 = await _approval(db, s1["id"], "case_update", {"case_id": case_id})
    ap2 = await _approval(db, s2["id"], "report_share")
    ap3 = await _approval(db, s3["id"], "platform_settings_update_ai")

    b1 = db_models.RunBatch(
        project_id=pid, name="P1 失败批次", status="failed", total_cases=2, passed=1, failed=1,
        failure_summary={"env": 1},
    )
    b2 = db_models.RunBatch(
        project_id=p2id, name="P2 失败批次", status="failed", total_cases=1, passed=0, failed=1,
        failure_summary={"assertion": 1},
    )
    db.add_all([b1, b2])
    await db.commit()
    await db.refresh(b1)
    await db.refresh(b2)

    await record_change(
        db, project_id=pid, entity_type="case", entity_id=str(case_id), action="update",
        summary="更新用例断言", before={"assertions": []}, after={"assertions": [{"type": "url_contains"}]},
        user_id=admin_user.id,
    )
    await db.commit()
    await record_change(
        db, project_id=p2id, entity_type="case", entity_id=str(case_id), action="update",
        summary="P2 变更", before=None, after={"x": 1}, user_id=admin_user.id,
    )
    await db.commit()
    await record_change(
        db, project_id=None, entity_type="profile", entity_id="1", action="update",
        summary="全局 Profile 变更", before=None, after={"max_turns": 30}, user_id=admin_user.id,
    )
    await db.commit()

    # ── 总览：admin 指定项目 ──
    ov = client.get(f"/api/harness/overview?project_id={pid}", cookies=admin_cookies)
    assert ov.status_code == 200, ov.text
    data = ov.json()
    assert data["project_id"] == pid
    assert data["pending_approvals"] == 1
    assert [x["id"] for x in data["pending_approval_items"]] == [ap1.id]
    assert data["pending_approval_items"][0]["tool_name"] == "case_update"
    assert "arguments" not in data["pending_approval_items"][0]  # 不泄露审批原始参数
    assert data["running_sessions"] == 1
    assert data["queued_sessions"] == 0
    assert data["recent_reports"][0]["batch_id"] == b1.id
    assert data["recent_reports"][0]["failed"] == 1
    assert data["asset_health"]["projects"] == 1
    assert data["asset_health"]["total"] == 1
    assert any(t["kind"] == "approval" for t in data["todo"])
    assert any(t["kind"] == "report" and str(b1.id) in t["target"] for t in data["todo"])
    assert data["generated_at"]

    # ── 总览：admin 不带项目（跨项目） ──
    ov_all = client.get("/api/harness/overview", cookies=admin_cookies)
    assert ov_all.status_code == 200, ov_all.text
    data_all = ov_all.json()
    assert data_all["pending_approvals"] == 3
    assert {x["id"] for x in data_all["pending_approval_items"]} == {ap1.id, ap2.id, ap3.id}
    assert data_all["running_sessions"] == 1
    assert data_all["queued_sessions"] == 2
    assert {r["batch_id"] for r in data_all["recent_reports"]} == {b1.id, b2.id}
    assert data_all["asset_health"]["projects"] == 2

    # ── 总览：普通项目成员只看可访问项目；settings 审批/会话不可见 ──
    ov_m = client.get(f"/api/harness/overview?project_id={pid}", cookies=member_cookies)
    assert ov_m.status_code == 200, ov_m.text
    data_m = ov_m.json()
    assert data_m["pending_approvals"] == 1
    assert data_m["running_sessions"] == 1
    assert data_m["queued_sessions"] == 0
    assert [r["batch_id"] for r in data_m["recent_reports"]] == [b1.id]
    assert data_m["asset_health"]["projects"] == 1
    assert all(t.get("project_id") in (None, pid) for t in data_m["todo"])
    ov_m_all = client.get("/api/harness/overview", cookies=member_cookies)
    assert ov_m_all.status_code == 200
    data_ma = ov_m_all.json()
    assert data_ma["pending_approvals"] == 1
    assert data_ma["running_sessions"] == 1
    assert data_ma["queued_sessions"] == 0  # 排除 p2 与 settings
    assert {r["batch_id"] for r in data_ma["recent_reports"]} == {b1.id}

    # 非成员跨项目 403；无项目用户总览为空
    assert client.get(f"/api/harness/overview?project_id={pid}", cookies=tester_cookies).status_code == 403
    assert client.get(f"/api/harness/overview?project_id={p2id}", cookies=member_cookies).status_code == 403
    ov_t = client.get("/api/harness/overview", cookies=tester_cookies)
    assert ov_t.status_code == 200, ov_t.text
    assert ov_t.json()["pending_approvals"] == 0
    assert ov_t.json()["recent_reports"] == []
    assert ov_t.json()["asset_health"]["projects"] == 0

    # ── 洞察摘要：surface 白名单、settings 仅 admin、读路径不调用 LLM ──
    _no_llm(monkeypatch)
    ins = client.get(f"/api/harness/insights?surface=assets&project_id={pid}", cookies=admin_cookies)
    assert ins.status_code == 200, ins.text
    body = ins.json()
    assert body["surface"] == "assets" and body["project_id"] == pid
    assert isinstance(body["summary"], str) and body["summary"]
    assert body["source"] == "rule"
    assert isinstance(body["highlights"], list) and isinstance(body["actions"], list)
    assert client.get(f"/api/harness/insights?surface=assets&project_id={pid}", cookies=member_cookies).status_code == 200
    assert client.get(f"/api/harness/insights?surface=assets&project_id={pid}", cookies=tester_cookies).status_code == 403
    assert client.get("/api/harness/insights?surface=settings", cookies=member_cookies).status_code == 403
    assert client.get("/api/harness/insights?surface=settings", cookies=admin_cookies).status_code == 200
    assert client.get(f"/api/harness/insights?surface=bogus&project_id={pid}", cookies=admin_cookies).status_code == 422
    # refresh=True 但无模型 → 回落规则，不报错
    ins_r = client.get(f"/api/harness/insights?surface=assets&project_id={pid}&refresh=true", cookies=admin_cookies)
    assert ins_r.status_code == 200, ins_r.text
    assert ins_r.json()["source"] == "rule"

    # ── 变更记录：按项目权限过滤，全局设置行仅 admin ──
    ch = client.get(f"/api/harness/changes?project_id={pid}", cookies=admin_cookies)
    assert ch.status_code == 200, ch.text
    items = ch.json()["items"]
    assert items and all(i["project_id"] == pid for i in items)
    assert any(i["entity_type"] == "case" and i["entity_id"] == str(case_id) for i in items)
    ch_ent = client.get(
        f"/api/harness/changes?entity_type=case&entity_id={case_id}", cookies=admin_cookies
    )
    assert ch_ent.status_code == 200
    # admin 跨项目可见同一实体的多条记录；成员会在下文验证只看得到 pid 的变更
    assert {i["project_id"] for i in ch_ent.json()["items"]} == {pid, p2id}

    ch_m = client.get("/api/harness/changes", cookies=member_cookies)
    assert ch_m.status_code == 200, ch_m.text
    assert ch_m.json()["items"]
    assert all(i["project_id"] == pid for i in ch_m.json()["items"])
    assert not any(i["entity_type"] == "profile" for i in ch_m.json()["items"])
    assert client.get(f"/api/harness/changes?project_id={p2id}", cookies=member_cookies).status_code == 403

    ch_t = client.get("/api/harness/changes", cookies=tester_cookies)
    assert ch_t.status_code == 200
    assert ch_t.json()["items"] == []
    ch_admin_global = client.get("/api/harness/changes?entity_type=profile", cookies=admin_cookies)
    assert ch_admin_global.status_code == 200
    assert any(i["project_id"] is None for i in ch_admin_global.json()["items"])
    assert client.get(f"/api/harness/changes?project_id={pid}&limit=0", cookies=admin_cookies).status_code == 422

    # ── 报告列表/详情/分析 ──
    await db.commit()  # 释放测试会话可能持有的读事务
    rl = client.get(f"/api/harness/reports?project_id={pid}", cookies=admin_cookies)
    assert rl.status_code == 200, rl.text
    assert any(i["id"] == b1.id for i in rl.json()["items"])
    await db.rollback()  # 结束共享测试会话的读事务，避免后续请求写会话被 SQLite 锁住
    assert client.get(f"/api/harness/reports?project_id={pid}", cookies=member_cookies).status_code == 200
    assert client.get(f"/api/harness/reports?project_id={pid}", cookies=tester_cookies).status_code == 403

    rd = client.get(f"/api/harness/reports/{b1.id}", cookies=admin_cookies)
    assert rd.status_code == 200, rd.text
    detail = rd.json()
    assert detail["batch_id"] == b1.id
    assert detail["analysis"]["source"] == "rule"
    assert detail["failure_summary"] == {"env": 1}
    assert client.get(f"/api/harness/reports/{b1.id}", cookies=member_cookies).status_code == 200
    assert client.get(f"/api/harness/reports/{b1.id}", cookies=tester_cookies).status_code == 404
    assert client.get(f"/api/harness/reports/{b2.id}", cookies=member_cookies).status_code == 404
    assert client.get("/api/harness/reports/999999", cookies=admin_cookies).status_code == 404

    an = client.post(f"/api/harness/reports/{b1.id}/analyze", json={"refresh": True}, cookies=admin_cookies)
    assert an.status_code == 200, an.text
    assert an.json()["batch_id"] == b1.id
    assert an.json()["source"] == "rule"
    assert "failures" in an.json() and "actions" in an.json()
    assert client.post(f"/api/harness/reports/{b1.id}/analyze", json={}, cookies=tester_cookies).status_code == 404


@pytest.mark.asyncio
async def test_report_share_public_and_permissions(client, admin_cookies, tester_cookies, sample_project, db):
    pid = sample_project["id"]
    batch = db_models.RunBatch(
        project_id=pid, name="分享批次 098", status="failed", total_cases=1, passed=0, failed=1,
        failure_summary={"env": 1},
    )
    db.add(batch)
    await db.commit()
    await db.refresh(batch)

    denied = client.post(f"/api/harness/reports/{batch.id}/share", json={}, cookies=tester_cookies)
    assert denied.status_code == 404, denied.text

    shared = client.post(f"/api/harness/reports/{batch.id}/share", json={}, cookies=admin_cookies)
    assert shared.status_code == 200, shared.text
    data = shared.json()
    token = data["token"]
    assert data["url"] == f"/api/harness/share/{token}"
    assert data["pdf_url"] == f"/api/harness/share/{token}/pdf"
    assert token[:8] in data["summary"] or "分享" in data["summary"]

    # 分享动作落变更记录
    changes = client.get(
        f"/api/harness/changes?entity_type=batch&entity_id={batch.id}", cookies=admin_cookies
    )
    assert changes.status_code == 200, changes.text
    assert any(i["action"] == "share" for i in changes.json()["items"])
    # 再次分享复用 token
    again = client.post(f"/api/harness/reports/{batch.id}/share", json={}, cookies=admin_cookies)
    assert again.status_code == 200 and again.json()["token"] == token

    # 公开只读：免登录 HTML / PDF
    client.cookies.clear()
    html = client.get(data["url"])
    assert html.status_code == 200, html.text[:300]
    assert "分享批次 098" in html.text
    pdf = client.get(data["pdf_url"])
    assert pdf.status_code == 200
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content[:5] == b"%PDF-"


@pytest.mark.asyncio
async def test_settings_profiles_resources_and_admin_gate(
    client, admin_cookies, tester_cookies, sample_project, db,
):
    pid = sample_project["id"]
    await _member(db, pid)
    member_cookies = _login(client, "native_member", "Member@2024")

    # 设置总览/体检/Profile 列表：仅 admin
    ov = client.get(f"/api/harness/settings/overview?project_id={pid}", cookies=admin_cookies)
    assert ov.status_code == 200, ov.text
    data = ov.json()
    assert set(data) >= {"ai", "profiles", "tools", "workers", "recent_changes", "generated_at"}
    assert data["ai"]["api_key_set"] is False and data["ai"]["configured"] is False
    assert "api_key" not in data["ai"]
    profiles = {p["name"]: p for p in data["profiles"]}
    assert {"ui-executor", "ui-healer", "test-engineer", "platform-admin"} <= set(profiles)
    assert all("api_key" not in p for p in data["profiles"])

    for cookies in (member_cookies, tester_cookies):
        assert client.get(f"/api/harness/settings/overview?project_id={pid}", cookies=cookies).status_code == 403
        assert client.get("/api/harness/settings/overview", cookies=cookies).status_code == 403
        assert client.post("/api/harness/settings/check", json={"project_id": pid}, cookies=cookies).status_code == 403
        assert client.get("/api/harness/profiles", cookies=cookies).status_code == 403
        profile_id = profiles["test-engineer"]["id"]
        assert client.put(f"/api/harness/profiles/{profile_id}", json={"display_name": "越权"}, cookies=cookies).status_code == 403

    check = client.post("/api/harness/settings/check", json={"project_id": pid, "use_llm": False}, cookies=admin_cookies)
    assert check.status_code == 200, check.text
    chk = check.json()
    assert [c["id"] for c in chk["checks"]] == [
        "ai_config_complete", "ai_connection", "profiles_tools_valid",
        "approval_policy", "workers_online", "mcp_status",
    ]
    assert chk["source"] == "rule"

    plist = client.get("/api/harness/profiles", cookies=admin_cookies)
    assert plist.status_code == 200, plist.text
    items = plist.json()["items"]
    assert any(p["name"] == "test-engineer" for p in items)
    assert all("system_prompt" in p for p in items)
    te = next(p for p in items if p["name"] == "test-engineer")
    upd = client.put(
        f"/api/harness/profiles/{te['id']}", json={"display_name": "测试工程师·契约"}, cookies=admin_cookies
    )
    assert upd.status_code == 200, upd.text
    assert "display_name" in upd.json()["changed"]
    assert upd.json()["profile"]["display_name"] == "测试工程师·契约"
    ov2 = client.get(f"/api/harness/settings/overview?project_id={pid}", cookies=admin_cookies).json()
    assert next(p for p in ov2["profiles"] if p["name"] == "test-engineer")["display_name"] == "测试工程师·契约"
    # 未知工具拒绝
    bad = client.put(
        f"/api/harness/profiles/{te['id']}", json={"tool_allowlist": ["no_such_tool"]}, cookies=admin_cookies
    )
    assert bad.status_code == 422, bad.text
    assert client.put(f"/api/harness/profiles/{te['id']}", json={}, cookies=admin_cookies).status_code == 422
    assert client.put("/api/harness/profiles/999999", json={"display_name": "x"}, cookies=admin_cookies).status_code == 404

    # 执行资源：admin/成员可读，非成员跨项目 403
    res = client.get(f"/api/harness/execution/resources?project_id={pid}", cookies=admin_cookies)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True and body["summary"]
    assert set(body["data"]) >= {"workers_total", "workers_online", "queue_queued", "queue_running", "browsers_busy"}
    member_res = client.get(f"/api/harness/execution/resources?project_id={pid}", cookies=member_cookies)
    assert member_res.status_code == 200 and member_res.json()["ok"] is True
    assert client.get(f"/api/harness/execution/resources?project_id={pid}", cookies=tester_cookies).status_code == 404


@pytest.mark.asyncio
async def test_approval_decision_project_and_settings_permissions(
    client, admin_cookies, tester_cookies, sample_project, db,
):
    pid = sample_project["id"]
    await _member(db, pid)
    member_cookies = _login(client, "native_member", "Member@2024")
    p2 = client.post(
        "/api/projects/", json={"name": "审批另一项目", "base_url": "https://p2b.example"}, cookies=admin_cookies
    )
    p2id = p2.json()["id"]

    s1 = _create_session(client, admin_cookies, project_id=pid, surface="assets")
    s2 = _create_session(client, admin_cookies, project_id=p2id, surface="assets")
    s3 = _create_session(client, admin_cookies, project_id=None, surface="settings", goal="系统设置会话")
    ap1 = await _approval(db, s1["id"], "case_update", {"case_id": 805})
    ap2 = await _approval(db, s2["id"], "case_update", {"case_id": 805})
    ap3 = await _approval(db, s3["id"], "platform_settings_update_ai", {"api_key": "***"})

    # 非成员：403
    r = client.post(f"/api/agent/approvals/{ap1.id}/decision", json={"approved": True}, cookies=tester_cookies)
    assert r.status_code == 403, r.text

    # 项目成员可审批本项目会话；重复决策 409
    r = client.post(f"/api/agent/approvals/{ap1.id}/decision", json={"approved": True, "comment": "同意"}, cookies=member_cookies)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    rep = client.post(f"/api/agent/approvals/{ap1.id}/decision", json={"approved": False}, cookies=admin_cookies)
    assert rep.status_code == 409, rep.text
    # 审批决策事件已写入
    ev = client.get(f"/api/agent/sessions/{s1['id']}/events", cookies=member_cookies)
    assert ev.status_code == 200
    assert any(e["type"] == "approval_decided" for e in ev.json()["items"])

    # settings 会话/审批仅 admin：普通项目成员（即使会话带 project_id 或为创建者）均 403
    r = client.post(f"/api/agent/approvals/{ap3.id}/decision", json={"approved": True}, cookies=member_cookies)
    assert r.status_code == 403, r.text
    # 跨项目：成员不可审批 p2 会话
    r = client.post(f"/api/agent/approvals/{ap2.id}/decision", json={"approved": True}, cookies=member_cookies)
    assert r.status_code == 403, r.text
    # admin 可审批 settings / 跨项目
    r = client.post(f"/api/agent/approvals/{ap3.id}/decision", json={"approved": False, "comment": "暂不修改"}, cookies=admin_cookies)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "rejected"
    r = client.post(f"/api/agent/approvals/{ap2.id}/decision", json={"approved": True}, cookies=admin_cookies)
    assert r.status_code == 200, r.text

    # 不存在审批 404
    r = client.post("/api/agent/approvals/999999/decision", json={"approved": True}, cookies=admin_cookies)
    assert r.status_code == 404, r.text

    # 总览反映剩余待审批（全部已处理）
    ov = client.get("/api/harness/overview", cookies=admin_cookies)
    assert ov.status_code == 200
    assert ov.json()["pending_approvals"] == 0
