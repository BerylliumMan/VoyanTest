"""069：测试数据池 API 契约。"""
from __future__ import annotations


def test_data_pool_crud_and_masking(client, admin_cookies, sample_project):
    pid = sample_project["id"]
    created = client.post(
        f"/api/projects/{pid}/data-pools",
        json={"project_id": pid, "name": "契约数据池", "description": "test"},
        cookies=admin_cookies,
    )
    assert created.status_code == 201, created.text
    pool = created.json()
    assert pool["name"] == "契约数据池"
    assert pool["items"] == []

    item = client.post(
        f"/api/data-pools/{pool['id']}/items",
        json={"key": "token", "value": "abc123", "is_secret": True},
        cookies=admin_cookies,
    )
    assert item.status_code == 201, item.text
    assert item.json()["value"] == "******"

    listed = client.get(f"/api/data-pools/{pool['id']}/items", cookies=admin_cookies)
    assert listed.status_code == 200
    assert listed.json()["items"][0]["key"] == "token"

    resolved = client.get(f"/api/data-pools/{pool['id']}/resolve", cookies=admin_cookies)
    assert resolved.status_code == 200
    assert resolved.json()["values"]["token"] == "abc123"

    patched = client.patch(
        f"/api/data-pools/{pool['id']}",
        json={"description": "updated", "enabled": True},
        cookies=admin_cookies,
    )
    assert patched.status_code == 200
    assert patched.json()["description"] == "updated"

    detail = client.get(f"/api/data-pools/{pool['id']}", cookies=admin_cookies)
    assert detail.status_code == 200
    item_id = detail.json()["items"][0]["id"]
    deleted_item = client.delete(f"/api/data-pool-items/{item_id}", cookies=admin_cookies)
    assert deleted_item.status_code == 204
    deleted = client.delete(f"/api/data-pools/{pool['id']}", cookies=admin_cookies)
    assert deleted.status_code == 204
    missing = client.get(f"/api/data-pools/{pool['id']}", cookies=admin_cookies)
    assert missing.status_code == 404
