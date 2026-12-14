# tests/contract/test_module_api.py
"""模块 API 契约测试。"""
import pytest


class TestCreateModule:
    """POST /api/projects/{pid}/modules"""

    @pytest.mark.asyncio
    async def test_create_module_success(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid,
            "name": "新模块",
            "description": "模块描述",
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "新模块"
        assert data["project_id"] == pid

    @pytest.mark.asyncio
    async def test_create_module_project_id_mismatch(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": 99999,
            "name": "不匹配模块",
        }, cookies=admin_cookies)
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_create_module_project_not_found(self, client, admin_cookies):
        resp = client.post("/api/projects/99999/modules", json={
            "project_id": 99999,
            "name": "不存在项目模块",
        }, cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_create_module_empty_name(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid,
            "name": "",
        }, cookies=admin_cookies)
        assert resp.status_code == 422


class TestListModules:
    """GET /api/projects/{pid}/modules"""

    @pytest.mark.asyncio
    async def test_list_modules(self, client, admin_cookies, sample_project, sample_module):
        pid = sample_project["id"]
        resp = client.get(f"/api/projects/{pid}/modules", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        assert len(data) >= 1

    @pytest.mark.asyncio
    async def test_list_modules_project_not_found(self, client, admin_cookies):
        resp = client.get("/api/projects/99999/modules", cookies=admin_cookies)
        assert resp.status_code == 404


class TestGetModule:
    """GET /api/modules/{id}"""

    @pytest.mark.asyncio
    async def test_get_module_success(self, client, admin_cookies, sample_module):
        mid = sample_module["id"]
        resp = client.get(f"/api/modules/{mid}", cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["name"] == sample_module["name"]

    @pytest.mark.asyncio
    async def test_get_module_not_found(self, client, admin_cookies):
        resp = client.get("/api/modules/99999", cookies=admin_cookies)
        assert resp.status_code == 404


class TestUpdateModule:
    """PUT /api/modules/{id}"""

    @pytest.mark.asyncio
    async def test_update_module_name(self, client, admin_cookies, sample_module):
        mid = sample_module["id"]
        resp = client.put(f"/api/modules/{mid}", json={
            "project_id": sample_module["project_id"],
            "name": "更新后模块",
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["name"] == "更新后模块"

    @pytest.mark.asyncio
    async def test_update_module_not_found(self, client, admin_cookies):
        resp = client.put("/api/modules/99999", json={
            "project_id": 1, "name": "不存在",
        }, cookies=admin_cookies)
        assert resp.status_code == 404


class TestCircularRefProtection:
    """循环引用保护"""

    @pytest.mark.asyncio
    async def test_update_module_self_reference(self, client, admin_cookies, sample_module):
        """设置 parent_id 为自身应被拒绝"""
        mid = sample_module["id"]
        resp = client.put(f"/api/modules/{mid}", json={
            "parent_id": mid,
            "name": "自引用模块",
        }, cookies=admin_cookies)
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_update_module_circular_chain(self, client, admin_cookies, sample_project):
        """A→B→A 循环引用应被拒绝"""
        pid = sample_project["id"]
        # 创建模块 A
        resp_a = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "模块A",
        }, cookies=admin_cookies)
        a_id = resp_a.json()["id"]
        # 创建模块 B，parent_id = A
        resp_b = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "模块B", "parent_id": a_id,
        }, cookies=admin_cookies)
        b_id = resp_b.json()["id"]
        # 尝试将 A 的 parent_id 设为 B（形成 A→B→A 循环）
        resp = client.put(f"/api/modules/{a_id}", json={
            "parent_id": b_id,
            "name": "模块A",
        }, cookies=admin_cookies)
        assert resp.status_code == 400


class TestDeleteModuleProtection:
    """删除保护"""

    @pytest.mark.asyncio
    async def test_delete_module_with_testcases_returns_409(self, client, admin_cookies, sample_project):
        """删除含测试用例的模块应返回 409"""
        pid = sample_project["id"]
        # 创建模块
        mod_resp = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "有用例的模块",
        }, cookies=admin_cookies)
        mid = mod_resp.json()["id"]
        # 创建关联测试用例
        client.post("/api/testcases/", json={
            "project_id": pid,
            "module_id": mid,
            "name": "关联用例",
            "description": "测试",
            "steps": [{"step_order": 1, "description": "步骤1"}],
        }, cookies=admin_cookies)
        # 删除模块应返回 409
        del_resp = client.delete(f"/api/modules/{mid}", cookies=admin_cookies)
        assert del_resp.status_code == 409

    @pytest.mark.asyncio
    async def test_delete_module_cascade_children(self, client, admin_cookies, sample_project):
        """删除无用例的模块时子模块一并删除"""
        pid = sample_project["id"]
        # 创建父模块
        parent_resp = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "父模块",
        }, cookies=admin_cookies)
        parent_id = parent_resp.json()["id"]
        # 创建子模块
        child_resp = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "子模块", "parent_id": parent_id,
        }, cookies=admin_cookies)
        child_id = child_resp.json()["id"]
        # 删除父模块
        del_resp = client.delete(f"/api/modules/{parent_id}", cookies=admin_cookies)
        assert del_resp.status_code == 204
        # 子模块也应不存在
        child_check = client.get(f"/api/modules/{child_id}", cookies=admin_cookies)
        assert child_check.status_code == 404


class TestDeleteModule:
    """DELETE /api/modules/{id}"""

    @pytest.mark.asyncio
    async def test_delete_module_success(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        # 创建模块
        create_resp = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "待删模块",
        }, cookies=admin_cookies)
        mid = create_resp.json()["id"]
        # 删除
        del_resp = client.delete(f"/api/modules/{mid}", cookies=admin_cookies)
        assert del_resp.status_code == 204

    @pytest.mark.asyncio
    async def test_delete_module_not_found(self, client, admin_cookies):
        resp = client.delete("/api/modules/99999", cookies=admin_cookies)
        assert resp.status_code == 404


class TestModuleTree:
    """GET /api/projects/{pid}/modules/tree"""

    @pytest.mark.asyncio
    async def test_tree_empty(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.get(f"/api/projects/{pid}/modules/tree", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_tree_with_modules(self, client, admin_cookies, sample_project, sample_module):
        pid = sample_project["id"]
        resp = client.get(f"/api/projects/{pid}/modules/tree", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        assert len(data) >= 1

    @pytest.mark.asyncio
    async def test_tree_hierarchical(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        parent = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "父",
        }, cookies=admin_cookies).json()
        client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "子", "parent_id": parent["id"],
        }, cookies=admin_cookies)
        resp = client.get(f"/api/projects/{pid}/modules/tree", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) >= 1


class TestModuleDescendants:
    """GET /api/modules/{id}/descendants"""

    @pytest.mark.asyncio
    async def test_descendants_found(self, client, admin_cookies, sample_module):
        mid = sample_module["id"]
        resp = client.get(f"/api/modules/{mid}/descendants", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert "module_ids" in data
        assert mid in data["module_ids"]

    @pytest.mark.asyncio
    async def test_descendants_with_children(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        parent = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "父",
        }, cookies=admin_cookies).json()
        child = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "子", "parent_id": parent["id"],
        }, cookies=admin_cookies).json()
        resp = client.get(f"/api/modules/{parent['id']}/descendants", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert parent["id"] in data["module_ids"]
        assert child["id"] in data["module_ids"]

    @pytest.mark.asyncio
    async def test_descendants_not_found(self, client, admin_cookies):
        resp = client.get("/api/modules/99999/descendants", cookies=admin_cookies)
        assert resp.status_code == 404


class TestCreateModuleParentPaths:
    """POST /api/projects/{pid}/modules - parent_id validation paths"""

    @pytest.mark.asyncio
    async def test_create_module_parent_not_found(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "孤儿模块", "parent_id": 99999,
        }, cookies=admin_cookies)
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_create_module_parent_wrong_project(self, client, admin_cookies, sample_project, sample_module):
        pid = sample_project["id"]
        other_pid_resp = client.post("/api/projects/", json={
            "name": "Other", "description": "x", "base_url": "https://x.com",
            "browser": "chromium", "headless": True,
        }, cookies=admin_cookies)
        other_pid = other_pid_resp.json()["id"]
        other_module = client.post(f"/api/projects/{other_pid}/modules", json={
            "project_id": other_pid, "name": "其他模块",
        }, cookies=admin_cookies).json()
        resp = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "x", "parent_id": other_module["id"],
        }, cookies=admin_cookies)
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_create_module_with_valid_parent(self, client, admin_cookies, sample_module):
        mid = sample_module["id"]
        resp = client.post(f"/api/projects/{mid}/modules", json={
            "project_id": mid, "name": "子模块", "parent_id": mid,
        }, cookies=admin_cookies)
        assert resp.status_code == 200


class TestUpdateModuleParent:
    """PUT /api/modules/{id} - update with parent_id"""

    @pytest.mark.asyncio
    async def test_update_module_set_valid_parent(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        mod1 = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "mod1",
        }, cookies=admin_cookies).json()
        mod2 = client.post(f"/api/projects/{pid}/modules", json={
            "project_id": pid, "name": "mod2",
        }, cookies=admin_cookies).json()
        resp = client.put(f"/api/modules/{mod2['id']}", json={
            "parent_id": mod1["id"],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
