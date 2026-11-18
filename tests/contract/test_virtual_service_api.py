"""069：服务虚拟化 API 契约。"""
from __future__ import annotations


def test_virtual_service_crud(client, admin_cookies, sample_project):
    pid = sample_project["id"]
    bad = client.post(
        f"/api/projects/{pid}/virtual-services",
        json={"project_id": pid, "match_prefix": "ftp://x", "target_prefix": "http://y"},
        cookies=admin_cookies,
    )
    assert bad.status_code in (400, 422)

    created = client.post(
        f"/api/projects/{pid}/virtual-services",
        json={
            "project_id": pid,
            "name": "支付桩",
            "match_prefix": "https://api.pay.example",
            "target_prefix": "http://stub:9100",
            "environment_id": None,
        },
        cookies=admin_cookies,
    )
    assert created.status_code == 201, created.text
    svc = created.json()
    assert svc["match_prefix"].startswith("https://")

    listed = client.get(f"/api/projects/{pid}/virtual-services", cookies=admin_cookies)
    assert listed.status_code == 200
    assert any(s["id"] == svc["id"] for s in listed.json()["items"])

    patched = client.patch(
        f"/api/virtual-services/{svc['id']}",
        json={"enabled": False, "description": "off"},
        cookies=admin_cookies,
    )
    assert patched.status_code == 200
    assert patched.json()["enabled"] is False

    deleted = client.delete(f"/api/virtual-services/{svc['id']}", cookies=admin_cookies)
    assert deleted.status_code == 204
    missing = client.get(f"/api/virtual-services/{svc['id']}", cookies=admin_cookies)
    assert missing.status_code == 404
