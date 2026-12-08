"""080：元素库 API 契约。"""

from __future__ import annotations


def test_element_crud_sync_heal(client, admin_cookies, tester_cookies, sample_project):
    pid = sample_project["id"]
    folder = client.post("/api/elements", json={
        "project_id": pid, "name": "登录页", "is_folder": True,
    }, cookies=admin_cookies)
    assert folder.status_code == 201, folder.text
    fid = folder.json()["id"]

    el = client.post("/api/elements", json={
        "project_id": pid,
        "name": "登录按钮",
        "parent_id": fid,
        "locator_value": 'page.get_by_role("button", name="登录")',
        "locator_chain": [
            {"type": "role", "role": "button", "name": "登录"},
            {"type": "css", "value": "#login"},
        ],
    }, cookies=admin_cookies)
    assert el.status_code == 201, el.text
    eid = el.json()["id"]
    assert len(el.json()["locator_chain"]) == 2

    got = client.get(f"/api/elements/{eid}", cookies=admin_cookies)
    assert got.status_code == 200

    lst = client.get(f"/api/projects/{pid}/elements", cookies=admin_cookies)
    assert lst.status_code == 200
    assert len(lst.json()) == 2

    # 非项目成员不可见
    forbidden = client.get(f"/api/projects/{pid}/elements", cookies=tester_cookies)
    assert forbidden.status_code == 403

    # 删除非空文件夹 -> 409
    assert client.delete(f"/api/elements/{fid}", cookies=admin_cookies).status_code == 409

    # 自愈写回：新定位为主，旧定位进候选链
    healed = client.post(f"/api/elements/{eid}/heal", json={
        "locator": 'get_by_test_id("login-btn")',
    }, cookies=admin_cookies)
    assert healed.status_code == 200, healed.text
    body = healed.json()
    assert "login-btn" in body["locator_value"]
    assert any(c.get("type") == "role" for c in body["locator_chain"])

    bad = client.post(f"/api/elements/{eid}/heal", json={"locator": "not a locator ???"},
                      cookies=admin_cookies)
    assert bad.status_code == 400

    assert client.delete(f"/api/elements/{eid}", cookies=admin_cookies).status_code == 204
    assert client.delete(f"/api/elements/{fid}", cookies=admin_cookies).status_code == 204
