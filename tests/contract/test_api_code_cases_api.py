"""063：后端代码生成接口用例契约测试。"""

import pytest

from app.models.api_test import ApiDefinition


@pytest.fixture(autouse=True)
def _mark_db_ready(db):
    import app.database as db_mod

    previous = db_mod.AsyncSessionLocal
    wrapper = db_mod._LazySessionMaker()
    wrapper.configure(previous)
    db_mod.AsyncSessionLocal = wrapper
    yield
    db_mod.AsyncSessionLocal = previous


def _bind(client, cookies, project_id, **extra):
    body = {
        "project_id": project_id,
        "repo_url": "https://git.example.com/acme/demo.git",
        "branch": "main",
        "auth_type": "https_token",
        "auth_secret": "token",
        "sync_mode": "manual",
    }
    body.update(extra)
    return client.post("/api/api-test/repos", json=body, cookies=cookies)


async def _seed_definitions(db, project_id, n=2):
    rows = []
    for i in range(n):
        row = ApiDefinition(
            project_id=project_id,
            name=f"GET /demo/{i}",
            method="GET",
            path=f"/demo/{i}",
            source="spring",
            extractor="spring_source",
            status="active",
            request_schema={"params": [], "body": {"content_type": "none"}},
            response_schema={},
        )
        db.add(row)
        rows.append(row)
    await db.commit()
    for row in rows:
        await db.refresh(row)
    return rows


@pytest.mark.asyncio
async def test_coverage_and_generate(client, admin_cookies, sample_project, db):
    project_id = sample_project["id"]
    assert _bind(client, admin_cookies, project_id).status_code == 201
    await _seed_definitions(db, project_id, 2)

    cov = client.get(f"/api/api-test/repos/{project_id}/case-coverage", cookies=admin_cookies)
    assert cov.status_code == 200, cov.text
    body = cov.json()
    assert body["total_definitions"] == 2
    assert body["uncovered_definitions"] == 2

    dry = client.post(
        f"/api/api-test/repos/{project_id}/generate-cases",
        json={"dry_run": True, "max_definitions": 10},
        cookies=admin_cookies,
    )
    assert dry.status_code == 200, dry.text
    assert dry.json()["estimated_cases"] >= 1

    first = client.post(
        f"/api/api-test/repos/{project_id}/generate-cases",
        json={"max_definitions": 10},
        cookies=admin_cookies,
    )
    assert first.status_code == 200, first.text
    assert first.json()["cases_created"] >= 1

    second = client.post(
        f"/api/api-test/repos/{project_id}/generate-cases",
        json={"max_definitions": 10},
        cookies=admin_cookies,
    )
    assert second.status_code == 200
    assert second.json()["cases_created"] == 0

    cov2 = client.get(f"/api/api-test/repos/{project_id}/case-coverage", cookies=admin_cookies)
    assert cov2.json()["covered_definitions"] >= 1


def test_generate_validation_and_permission(client, admin_cookies, tester_cookies, sample_project):
    project_id = sample_project["id"]
    assert _bind(client, admin_cookies, project_id).status_code == 201

    bad = client.post(
        f"/api/api-test/repos/{project_id}/generate-cases",
        json={"max_definitions": 300},
        cookies=admin_cookies,
    )
    assert bad.status_code == 422

    forbidden = client.get(
        f"/api/api-test/repos/{project_id}/case-coverage", cookies=tester_cookies
    )
    assert forbidden.status_code == 403


def test_async_generate_requires_queue(client, admin_cookies, sample_project):
    project_id = sample_project["id"]
    assert _bind(client, admin_cookies, project_id).status_code == 201
    resp = client.post(
        f"/api/api-test/repos/{project_id}/generate-cases",
        json={"async": True},
        cookies=admin_cookies,
    )
    assert resp.status_code == 400
    assert "队列未启用" in resp.json()["detail"]


def test_generate_without_binding_404(client, admin_cookies, sample_project):
    project_id = sample_project["id"]
    resp = client.post(
        f"/api/api-test/repos/{project_id}/generate-cases",
        json={},
        cookies=admin_cookies,
    )
    assert resp.status_code == 404


def test_binding_flag_roundtrip(client, admin_cookies, sample_project):
    project_id = sample_project["id"]
    resp = _bind(client, admin_cookies, project_id, auto_generate_cases=True)
    assert resp.status_code == 201
    assert resp.json()["binding"]["auto_generate_cases"] is True
    got = client.get(f"/api/api-test/repos/{project_id}", cookies=admin_cookies)
    assert got.json()["binding"]["auto_generate_cases"] is True
