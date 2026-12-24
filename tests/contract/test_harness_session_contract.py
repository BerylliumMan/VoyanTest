"""098 Harness 会话契约：surface/context 透传、白名单、settings 仅 admin。"""

from __future__ import annotations

import pytest

from app import db_models
from app.auth import hash_password


async def _member(db, project_id: int, username: str = "harness_session_member"):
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
    return row


def _login(client, username: str, password: str):
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.cookies


@pytest.mark.asyncio
async def test_surface_and_context_roundtrip(client, admin_cookies, tester_cookies, sample_project, db):
    pid = sample_project["id"]
    await _member(db, pid)
    member_cookies = _login(client, "harness_session_member", "Member@2024")

    # 正常创建：surface=assets + 白名单 context 回显在创建/详情/列表
    created = client.post(
        "/api/agent/sessions",
        json={
            "goal": "检查 UI 用例资产并补断言",
            "project_id": pid,
            "profile_name": "ui-executor",
            "title": "资产域会话",
            "surface": "assets",
            "context": {"project_id": pid, "tab": "ui", "selected_ids": [1, 2], "cmd": "检查"},
            "auto_start": False,
        },
        cookies=member_cookies,
    )
    assert created.status_code == 200, created.text
    session = created.json()
    assert session["surface"] == "assets"
    assert session["context"] == {"project_id": pid, "tab": "ui", "selected_ids": [1, 2], "cmd": "检查"}
    sid = session["id"]

    detail = client.get(f"/api/agent/sessions/{sid}", cookies=member_cookies)
    assert detail.status_code == 200, detail.text
    assert detail.json()["surface"] == "assets"
    assert detail.json()["context"]["tab"] == "ui"

    listed = client.get(f"/api/agent/sessions?surface=assets&project_id={pid}", cookies=member_cookies)
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    assert any(x["id"] == sid and x["surface"] == "assets" for x in items)
    # 域筛选生效：tasks 列表不应包含 assets 会话
    tasks = client.get(f"/api/agent/sessions?surface=tasks&project_id={pid}", cookies=member_cookies)
    assert tasks.status_code == 200
    assert all(x["id"] != sid for x in tasks.json()["items"])

    # 其他域同样透传
    for surface in ("tasks", "execution", "reports"):
        resp = client.post(
            "/api/agent/sessions",
            json={
                "goal": f"{surface} 域会话",
                "project_id": pid,
                "profile_name": "ui-executor",
                "surface": surface,
                "context": {"project_id": pid, "surface": surface},
                "auto_start": False,
            },
            cookies=member_cookies,
        )
        assert resp.status_code == 200, (surface, resp.text)
        assert resp.json()["surface"] == surface


@pytest.mark.asyncio
async def test_surface_context_validation_and_settings_admin_only(client, admin_cookies, tester_cookies, sample_project, db):
    pid = sample_project["id"]
    await _member(db, pid)
    member_cookies = _login(client, "harness_session_member", "Member@2024")

    # 未知 surface
    bad = client.post(
        "/api/agent/sessions",
        json={"goal": "x", "project_id": pid, "surface": "nope", "auto_start": False},
        cookies=admin_cookies,
    )
    assert bad.status_code == 422
    # 非 settings 必须有 project_id
    missing = client.post(
        "/api/agent/sessions",
        json={"goal": "x", "surface": "assets", "auto_start": False},
        cookies=admin_cookies,
    )
    assert missing.status_code == 422
    # context 字段白名单
    unknown = client.post(
        "/api/agent/sessions",
        json={"goal": "x", "project_id": pid, "surface": "tasks", "context": {"evil": 1}, "auto_start": False},
        cookies=admin_cookies,
    )
    assert unknown.status_code == 422
    # context 非对象
    bad_ctx = client.post(
        "/api/agent/sessions",
        json={"goal": "x", "project_id": pid, "surface": "tasks", "context": ["a"], "auto_start": False},
        cookies=admin_cookies,
    )
    assert bad_ctx.status_code == 422

    # 非 admin 不能创建 settings 会话
    denied = client.post(
        "/api/agent/sessions",
        json={"goal": "改模型", "project_id": pid, "surface": "settings", "auto_start": False},
        cookies=member_cookies,
    )
    assert denied.status_code == 403, denied.text
    # 非 admin 不能 list settings
    denied_list = client.get("/api/agent/sessions?surface=settings", cookies=member_cookies)
    assert denied_list.status_code == 403, denied_list.text
    # 非 admin 不能使用 platform-admin profile
    denied_profile = client.post(
        "/api/agent/sessions",
        json={"goal": "改模型", "project_id": pid, "profile_name": "platform-admin", "auto_start": False},
        cookies=member_cookies,
    )
    assert denied_profile.status_code == 403, denied_profile.text

    # admin 创建 settings 会话：project_id 可空，默认 platform-admin，surface/context 回显
    admin_settings = client.post(
        "/api/agent/sessions",
        json={
            "goal": "查看系统体检",
            "surface": "settings",
            "context": {"surface": "settings", "tab": "health"},
            "auto_start": False,
        },
        cookies=admin_cookies,
    )
    assert admin_settings.status_code == 200, admin_settings.text
    row = admin_settings.json()
    assert row["surface"] == "settings"
    assert row["project_id"] is None
    assert row["profile_name"] == "platform-admin"
    assert row["context"] == {"surface": "settings", "tab": "health"}

    # admin list 可按 surface=settings 过滤
    settings_list = client.get("/api/agent/sessions?surface=settings", cookies=admin_cookies)
    assert settings_list.status_code == 200, settings_list.text
    assert any(x["id"] == row["id"] for x in settings_list.json()["items"])
    # tester 无项目也应被拒绝（settings 仅 admin）
    denied_tester = client.get("/api/agent/sessions?surface=settings", cookies=tester_cookies)
    assert denied_tester.status_code == 403
