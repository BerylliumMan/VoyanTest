"""068：影响域 / GitLab webhook 契约。"""

from __future__ import annotations


def _area(client, cookies, pid, **over):
    body = {"project_id": pid, "name": "用户模块",
            "code_patterns": ["src/pages/Users.tsx"], "surface_patterns": ["/users"]}
    body.update(over)
    return client.post(f"/api/projects/{pid}/impact-areas", json=body, cookies=cookies)


def test_impact_area_crud_and_preview(client, admin_cookies, sample_project):
    pid = sample_project["id"]
    created = _area(client, admin_cookies, pid)
    assert created.status_code == 201, created.text
    area_id = created.json()["id"]
    assert client.get(f"/api/projects/{pid}/impact-areas", cookies=admin_cookies).json()["items"]
    prev = client.post("/api/impact/preview", json={"project_id": pid, "changed_files": ["src/pages/Users.tsx"]},
                       cookies=admin_cookies)
    assert prev.status_code == 200
    assert prev.json()["areas"][0]["id"] == area_id
    assert client.delete(f"/api/impact-areas/{area_id}", cookies=admin_cookies).status_code == 204


def test_gitlab_webhook_token_and_dedupe(client, admin_cookies, sample_project):
    pid = sample_project["id"]
    created = client.post(f"/api/projects/{pid}/gitlab-integrations", json={
        "project_id": pid, "name": "gitlab", "gitlab_project": "group/app", "branch": "main",
    }, cookies=admin_cookies)
    assert created.status_code == 201, created.text
    data = created.json()
    iid, secret = data["id"], data["webhook_secret"]
    url = f"/api/integrations/gitlab/{iid}/webhook"
    payload = {"ref": "refs/heads/main", "after": "abc123",
               "commits": [{"added": [], "modified": ["src/pages/Users.tsx"], "removed": []}]}
    bad = client.post(url, json=payload, headers={"X-Gitlab-Token": "wrong"})
    assert bad.status_code == 401
    first = client.post(url, json=payload, headers={"X-Gitlab-Token": secret})
    assert first.status_code == 200, first.text
    second = client.post(url, json=payload, headers={"X-Gitlab-Token": secret})
    assert second.status_code == 200
    assert second.json().get("skipped") is True
