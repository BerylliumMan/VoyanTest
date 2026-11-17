def test_impact_llm_params_and_validation(client, admin_cookies, sample_project, monkeypatch):
    captured = {}

    async def fake_preview(db, pid, files, use_llm=True):
        captured["use_llm"] = use_llm
        return {"project_id": pid, "changed_files": files, "pages": [], "cases": [],
                "case_ids": [], "unmatched": files,
                "llm": {"used": True, "pages": [], "case_ids": [], "warnings": []}}

    monkeypatch.setattr("app.services.ui_impact.preview_impact", fake_preview)
    resp = client.post(
        "/api/ui-pages/impact/preview",
        json={"project_id": sample_project["id"], "changed_files": ["src/shared/a.ts"],
              "use_llm": True},
        cookies=admin_cookies,
    )
    assert resp.status_code == 200, resp.text
    assert captured["use_llm"] is True
    assert resp.json()["llm"]["used"] is True

    bad = client.post(
        "/api/ui-pages/impact/run",
        json={"project_id": sample_project["id"], "changed_files": ["a.ts"],
              "llm_min_confidence": 1.5},
        cookies=admin_cookies,
    )
    assert bad.status_code == 422


def test_diagnosis_and_assertion_suggest_not_found(client, admin_cookies):
    diagnosis = client.get("/api/reports/runs/999999/diagnosis", cookies=admin_cookies)
    assert diagnosis.status_code == 404

    suggest = client.post(
        "/api/recordings/not-a-session/assertions/suggest",
        json={"max_items": 3},
        cookies=admin_cookies,
    )
    assert suggest.status_code == 404
