"""064：前端页面/生成 API 契约。"""

from __future__ import annotations

import uuid

import pytest

from app import db_models
from app.models.ui_page import UiGenerationSession, UiPage


def _bind(client, cookies, project_id: int):
    resp = client.post(
        "/api/ui-pages/repos",
        json={
            "project_id": project_id,
            "repo_url": "https://example.com/fe.git",
            "branch": "main",
            "auth_type": "https_token",
            "auth_secret": "user:token",
            "source_root": "frontend",
        },
        cookies=cookies,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_ui_pages_bind_sync_capture_generate_import(
    client, db, admin_cookies, sample_project, monkeypatch
):
    pid = sample_project["id"]
    bound = _bind(client, admin_cookies, pid)
    assert bound["has_secret"] is True
    assert "auth_secret" not in bound

    dup = client.post(
        "/api/ui-pages/repos",
        json={"project_id": pid, "repo_url": "https://x/y.git"},
        cookies=admin_cookies,
    )
    assert dup.status_code == 409

    got = client.get(f"/api/ui-pages/repos/{pid}", cookies=admin_cookies)
    assert got.status_code == 200
    assert got.json()["binding"]["branch"] == "main"

    async def _fake_sync(db_session, binding):
        page = UiPage(project_id=pid, route="/users", name="用户管理", status="active")
        db_session.add(page)
        await db_session.commit()
        return {"status": "success", "framework": "react", "routes_found": 1,
                "added": 1, "updated": 0, "offline": 0, "commit": "abc", "warnings": []}

    monkeypatch.setattr("app.services.ui_sync.sync_binding", _fake_sync)
    synced = client.post(f"/api/ui-pages/repos/{pid}/sync", cookies=admin_cookies)
    assert synced.status_code == 200, synced.text
    assert synced.json()["framework"] == "react"

    pages = client.get(f"/api/ui-pages?project_id={pid}", cookies=admin_cookies)
    assert pages.status_code == 200
    page_id = pages.json()["items"][0]["id"]

    async def _fake_capture(db_session, *, project_id, environment_id, pages):
        row = await db_session.get(UiPage, page_id)
        row.elements = [{"role": "button", "name": "新建"}]
        row.page_title = "用户管理"
        await db_session.commit()
        return {"captured": 1, "failed": 0, "warnings": [],
                "items": [{"page_id": page_id, "ok": True, "elements_count": 1}]}

    monkeypatch.setattr("app.services.ui_capture.capture_pages", _fake_capture)
    cap = client.post(
        "/api/ui-pages/capture",
        json={"project_id": pid, "environment_id": 1, "page_ids": [page_id], "force": True},
        cookies=admin_cookies,
    )
    assert cap.status_code == 200, cap.text
    assert cap.json()["captured"] == 1

    async def _fake_gen(db_session, *, project_id, environment_id, pages, requirement,
                        max_per_page, user_id):
        sid = uuid.uuid4().hex
        db_session.add(
            UiGenerationSession(
                id=sid, project_id=project_id, page_ids=[page_id], status="completed",
                cases=[{"gen_case_id": "TC-1", "page_id": page_id, "title": "打开用户管理",
                        "test_steps": "1. 打开", "expected_result": "可见",
                        "structured_steps": [{"action": "click", "target_name": "新建"}]}],
                warnings=[], created_by=user_id,
            )
        )
        await db_session.commit()
        return {"session_id": sid, "cases": [{"gen_case_id": "TC-1", "page_id": page_id}],
                "warnings": []}

    monkeypatch.setattr("app.services.ui_case_gen.generate_for_pages", _fake_gen)
    gen = client.post(
        "/api/ui-pages/generate",
        json={"project_id": pid, "page_ids": [page_id]},
        cookies=admin_cookies,
    )
    assert gen.status_code == 200, gen.text
    sid = gen.json()["session_id"]

    async def _fake_import(db_session, *, session, selected_ids, module_id):
        return {"imported_count": 1, "skipped_count": 0, "test_case_ids": [999]}

    monkeypatch.setattr("app.services.ui_case_gen.import_generated", _fake_import)
    imp = client.post(
        f"/api/ui-pages/generate/{sid}/import",
        json={"selected_ids": ["TC-1"]},
        cookies=admin_cookies,
    )
    assert imp.status_code == 200, imp.text
    assert imp.json()["imported_count"] == 1

    cov = client.get(f"/api/ui-pages/coverage?project_id={pid}", cookies=admin_cookies)
    assert cov.status_code == 200
    assert "uncovered_pages" in cov.json()


def test_ui_pages_permission_403(client, sample_project, tester_cookies):
    denied = client.get(
        f"/api/ui-pages?project_id={sample_project['id']}", cookies=tester_cookies
    )
    assert denied.status_code == 403, denied.text


def test_impact_preview_and_run(client, admin_cookies, tester_cookies, sample_project, monkeypatch):
    project_id = sample_project["id"]

    async def fake_preview(db, pid, files, use_llm=True):
        return {"project_id": pid, "changed_files": files, "pages": [], "cases": [], "case_ids": [10, 11], "unmatched": []}

    async def fake_run(db, **kwargs):  # includes include_llm/llm_min_confidence
        return {"batch_id": 99, "case_ids": [10, 11], "pages": [], "unmatched": []}

    monkeypatch.setattr("app.services.ui_impact.preview_impact", fake_preview)
    monkeypatch.setattr("app.services.ui_impact.run_impact", fake_run)

    preview = client.post(
        "/api/ui-pages/impact/preview",
        json={"project_id": project_id, "changed_files": ["src/pages/Users.tsx"]},
        cookies=admin_cookies,
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["case_ids"] == [10, 11]

    run = client.post(
        "/api/ui-pages/impact/run",
        json={"project_id": project_id, "changed_files": ["src/pages/Users.tsx"]},
        cookies=admin_cookies,
    )
    assert run.status_code == 200, run.text
    assert run.json()["batch_id"] == 99

    forbidden = client.post(
        "/api/ui-pages/impact/preview",
        json={"project_id": project_id, "changed_files": ["a.tsx"]},
        cookies=tester_cookies,
    )
    assert forbidden.status_code == 403

    empty = client.post(
        "/api/ui-pages/impact/preview",
        json={"project_id": project_id, "changed_files": []},
        cookies=admin_cookies,
    )
    assert empty.status_code == 422
