# tests/contract/test_testcase_api.py
"""测试用例 API 契约测试 — CRUD / 列表 / 批量 / 执行 / 导入导出。"""
import asyncio
import io
import pytest
from sqlalchemy import select


class TestCreateTestCase:
    """POST /api/testcases/"""

    @pytest.mark.asyncio
    async def test_create_testcase_with_steps(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "带步骤用例",
            "description": "测试描述",
            "steps": [
                {"step_order": 1, "description": "打开首页"},
                {"step_order": 2, "description": "点击按钮"},
            ],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "带步骤用例"
        assert len(data["steps"]) == 2

    @pytest.mark.asyncio
    async def test_create_testcase_without_steps(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "无步骤用例",
            "steps": [],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert len(resp.json()["steps"]) == 0

    @pytest.mark.asyncio
    async def test_create_testcase_project_not_found(self, client, admin_cookies):
        resp = client.post("/api/testcases/", json={
            "project_id": 99999,
            "name": "不存在项目用例",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_create_testcase_empty_name(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "",
        }, cookies=admin_cookies)
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_create_testcase_unauthenticated(self, client, sample_project):
        client.cookies.clear()
        resp = client.post("/api/testcases/", json={
            "project_id": sample_project["id"],
            "name": "未认证用例",
        })
        assert resp.status_code in (401, 307)


class TestGetTestCase:
    """GET /api/testcases/{id}"""

    @pytest.mark.asyncio
    async def test_get_testcase_success(self, client, admin_cookies, sample_testcase):
        cid = sample_testcase["id"]
        resp = client.get(f"/api/testcases/{cid}", cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["name"] == sample_testcase["name"]

    @pytest.mark.asyncio
    async def test_get_testcase_not_found(self, client, admin_cookies):
        resp = client.get("/api/testcases/99999", cookies=admin_cookies)
        assert resp.status_code == 404


class TestUpdateTestCase:
    """PUT /api/testcases/{id}"""

    @pytest.mark.asyncio
    async def test_update_testcase_name(self, client, admin_cookies, sample_testcase):
        cid = sample_testcase["id"]
        resp = client.put(f"/api/testcases/{cid}", json={
            "name": "更新后用例",
            "description": "新描述",
            "module_id": None,
            "steps": [
                {"step_order": 1, "description": "新步骤1"},
                {"step_order": 2, "description": "新步骤2"},
            ],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "更新后用例"
        assert len(data["steps"]) == 2

    @pytest.mark.asyncio
    async def test_update_testcase_not_found(self, client, admin_cookies):
        resp = client.put("/api/testcases/99999", json={
            "name": "不存在",
            "steps": [],
        }, cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_update_testcase_unauthenticated(self, client, sample_testcase):
        client.cookies.clear()
        resp = client.put(f"/api/testcases/{sample_testcase['id']}", json={
            "name": "未认证更新",
            "steps": [],
        })
        assert resp.status_code in (401, 307)


class TestDeleteTestCase:
    """DELETE /api/testcases/{id}"""

    @pytest.mark.asyncio
    async def test_delete_testcase_success(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        # 创建后删除
        create_resp = client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "待删用例",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)
        cid = create_resp.json()["id"]
        del_resp = client.delete(f"/api/testcases/{cid}", cookies=admin_cookies)
        assert del_resp.status_code == 200

        # 验证已删除
        get_resp = client.get(f"/api/testcases/{cid}", cookies=admin_cookies)
        assert get_resp.status_code == 404

    @pytest.mark.asyncio
    async def test_delete_testcase_not_found(self, client, admin_cookies):
        resp = client.delete("/api/testcases/99999", cookies=admin_cookies)
        assert resp.status_code == 404


class TestTestCasePagination:
    """GET /api/testcases/project/{pid}/testcases & module/{mid}/testcases"""

    @pytest.mark.asyncio
    async def test_project_testcases_pagination(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        # 创建多个用例
        for i in range(5):
            client.post("/api/testcases/", json={
                "project_id": pid,
                "name": f"分页用例{i}",
                "steps": [{"step_order": 1, "description": f"步骤{i}"}],
            }, cookies=admin_cookies)

        resp = client.get(f"/api/testcases/project/{pid}/testcases?page=1&size=3", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_items"] >= 5
        assert len(data["items"]) == 3
        assert data["page"] == 1

    @pytest.mark.asyncio
    async def test_project_testcases_page2(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        for i in range(5):
            client.post("/api/testcases/", json={
                "project_id": pid,
                "name": f"分页2用例{i}",
                "steps": [{"step_order": 1, "description": f"步骤{i}"}],
            }, cookies=admin_cookies)

        resp = client.get(f"/api/testcases/project/{pid}/testcases?page=2&size=3", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["page"] == 2

    @pytest.mark.asyncio
    async def test_module_testcases_pagination(self, client, admin_cookies, sample_project, sample_module):
        mid = sample_module["id"]
        pid = sample_project["id"]
        for i in range(3):
            client.post("/api/testcases/", json={
                "project_id": pid,
                "module_id": mid,
                "name": f"模块用例{i}",
                "steps": [{"step_order": 1, "description": f"步骤{i}"}],
            }, cookies=admin_cookies)

        resp = client.get(f"/api/testcases/module/{mid}/testcases?page=1&size=10", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_items"] >= 3

    @pytest.mark.asyncio
    async def test_project_not_found_pagination(self, client, admin_cookies):
        resp = client.get("/api/testcases/project/99999/testcases", cookies=admin_cookies)
        assert resp.status_code == 404


class TestPreviewPlan:
    """POST /api/testcases/preview-plan"""

    @pytest.mark.asyncio
    async def test_preview_plan_with_valid_case(self, client, admin_cookies, sample_testcase):
        cid = sample_testcase["id"]
        resp = client.post("/api/testcases/preview-plan", json={"case_id": cid}, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["case_id"] == cid
        assert len(data["plan"]) >= 1

    @pytest.mark.asyncio
    async def test_preview_plan_zero_case_id(self, client, admin_cookies):
        resp = client.post("/api/testcases/preview-plan", json={"case_id": 0}, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["warning"] is not None

    @pytest.mark.asyncio
    async def test_preview_plan_not_found(self, client, admin_cookies):
        resp = client.post("/api/testcases/preview-plan", json={"case_id": 99999}, cookies=admin_cookies)
        assert resp.status_code == 404


class TestSearchTestCases:
    """GET /api/testcases/search"""

    @pytest.mark.asyncio
    async def test_search_with_query(self, client, admin_cookies, sample_project, sample_testcase):
        pid = sample_project["id"]
        resp = client.get(
            f"/api/testcases/search?project_id={pid}&q=Test",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "items" in data
        assert "total_items" in data
        assert data["page"] == 1
        assert data["size"] == 20
        assert any(item["id"] == sample_testcase["id"] for item in data["items"])

    @pytest.mark.asyncio
    async def test_search_empty_query_returns_all(self, client, admin_cookies, sample_project, sample_testcase):
        pid = sample_project["id"]
        resp = client.get(
            f"/api/testcases/search?project_id={pid}",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_items"] >= 1
        assert data["page"] == 1

    @pytest.mark.asyncio
    async def test_search_no_match(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.get(
            f"/api/testcases/search?project_id={pid}&q=xyz不可能匹配到",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_items"] == 0
        assert data["items"] == []

    @pytest.mark.asyncio
    async def test_search_with_pagination(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        for i in range(3):
            client.post("/api/testcases/", json={
                "project_id": pid,
                "name": f"分页搜索{i}",
                "steps": [{"step_order": 1, "description": f"步骤{i}"}],
            }, cookies=admin_cookies)

        resp = client.get(
            f"/api/testcases/search?project_id={pid}&q=分页&page=1&size=2",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["size"] == 2
        assert len(data["items"]) <= 2


class TestListInitTestCases:
    """GET /api/testcases/init-cases"""

    @pytest.mark.asyncio
    async def test_list_init_cases_empty(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.get(f"/api/testcases/init-cases?project_id={pid}", cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json() == []

    @pytest.mark.asyncio
    async def test_list_init_cases_returns_flagged(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        # 创建一个 init 用例
        create_resp = client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "初始化用例",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)
        cid = create_resp.json()["id"]
        # 标记为 init
        client.put(f"/api/testcases/{cid}/toggle-init", json={"is_init": True}, cookies=admin_cookies)

        resp = client.get(f"/api/testcases/init-cases?project_id={pid}", cookies=admin_cookies)
        assert resp.status_code == 200
        items = resp.json()
        assert any(c["id"] == cid for c in items)


class TestToggleInit:
    """PUT /api/testcases/{case_id}/toggle-init"""

    @pytest.mark.asyncio
    async def test_toggle_init_to_true(self, client, admin_cookies, sample_testcase):
        cid = sample_testcase["id"]
        resp = client.put(f"/api/testcases/{cid}/toggle-init", json={"is_init": True}, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["is_init"] is True

    @pytest.mark.asyncio
    async def test_toggle_init_to_false(self, client, admin_cookies, sample_testcase):
        cid = sample_testcase["id"]
        # 先设为 true
        client.put(f"/api/testcases/{cid}/toggle-init", json={"is_init": True}, cookies=admin_cookies)
        # 再设为 false
        resp = client.put(f"/api/testcases/{cid}/toggle-init", json={"is_init": False}, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["is_init"] is False

    @pytest.mark.asyncio
    async def test_toggle_init_not_found(self, client, admin_cookies):
        resp = client.put("/api/testcases/99999/toggle-init", json={"is_init": True}, cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_toggle_init_unauthenticated(self, client, sample_testcase):
        client.cookies.clear()
        resp = client.put(f"/api/testcases/{sample_testcase['id']}/toggle-init", json={"is_init": True})
        assert resp.status_code in (401, 307)

    @pytest.mark.asyncio
    async def test_toggle_init_forbidden_for_tester(self, client, tester_cookies, sample_testcase):
        resp = client.put(
            f"/api/testcases/{sample_testcase['id']}/toggle-init",
            json={"is_init": True},
            cookies=tester_cookies,
        )
        assert resp.status_code == 403


class TestModuleTestCasesNotFound:
    """GET /api/testcases/module/{module_id}/testcases - 404 path"""

    @pytest.mark.asyncio
    async def test_module_not_found(self, client, admin_cookies):
        resp = client.get("/api/testcases/module/99999/testcases", cookies=admin_cookies)
        assert resp.status_code == 404


class TestCreateTestCaseError:
    """POST /api/testcases/ - 内部错误路径 (line 29-31)"""

    @pytest.mark.asyncio
    async def test_create_testcase_internal_error(self, client, admin_cookies, sample_project, monkeypatch):
        """当 crud.create_test_case 抛出异常时，路由应返回 400。"""
        from app.routers.testcase import crud as crud_router

        def _boom(db, case):
            raise RuntimeError("simulated database failure")

        monkeypatch.setattr(crud_router.crud, "create_test_case", _boom)
        resp = client.post("/api/testcases/", json={
            "project_id": sample_project["id"],
            "name": "失败用例",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)
        assert resp.status_code == 400
        assert "失败" in resp.json()["detail"]


class TestUpdateTestCaseError:
    """PUT /api/testcases/{case_id} - 内部错误路径 (line 92-94)"""

    @pytest.mark.asyncio
    async def test_update_testcase_internal_error(self, client, admin_cookies, sample_testcase, monkeypatch):
        from app.routers.testcase import crud as crud_router

        def _boom(db, case_id, case):
            raise RuntimeError("simulated update failure")

        monkeypatch.setattr(crud_router.crud, "update_test_case", _boom)
        resp = client.put(f"/api/testcases/{sample_testcase['id']}", json={
            "name": "x",
            "steps": [],
        }, cookies=admin_cookies)
        assert resp.status_code == 500


class TestDeleteTestCaseError:
    """DELETE /api/testcases/{case_id} - 内部错误路径 (line 76-78)"""

    @pytest.mark.asyncio
    async def test_delete_testcase_internal_error(self, client, admin_cookies, sample_testcase, monkeypatch):
        from app.routers.testcase import crud as crud_router

        def _boom(db, case_id):
            raise RuntimeError("simulated delete failure")

        monkeypatch.setattr(crud_router.crud, "delete_test_case", _boom)
        resp = client.delete(f"/api/testcases/{sample_testcase['id']}", cookies=admin_cookies)
        assert resp.status_code == 500


class TestRunTestCase:
    """POST /api/testcases/{case_id}/run"""

    @pytest.mark.asyncio
    async def test_run_testcase_success(self, client, admin_cookies, sample_testcase, monkeypatch):
        """基本成功路径：mock run_test_case 避免真实 Playwright 执行。"""
        from app.routers.testcase import execution as exec_module

        async def _fake_run(case_id, batch_id, environment_id=None, **kwargs):
            return None

        monkeypatch.setattr(exec_module, "run_test_case", _fake_run)

        cid = sample_testcase["id"]
        resp = client.post(f"/api/testcases/{cid}/run", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert "id" in data
        assert "batch_id" in data
        assert data["status"] == "running"
        assert data["batch_id"] == data["id"]

    @pytest.mark.asyncio
    async def test_run_testcase_with_environment(self, client, admin_cookies, sample_testcase, sample_project, monkeypatch):
        """带 environment_id 参数。"""
        from app.routers.testcase import execution as exec_module

        async def _fake_run(case_id, batch_id, environment_id=None, **kwargs):
            return None

        monkeypatch.setattr(exec_module, "run_test_case", _fake_run)

        env_resp = client.post(
            f"/api/projects/{sample_project['id']}/environments",
            json={
                "name": "测试环境",
                "base_url": "https://test.example.com",
                "browser": "chromium",
                "headless": True,
            },
            cookies=admin_cookies,
        )
        assert env_resp.status_code == 200, env_resp.text
        env_id = env_resp.json()["id"]

        cid = sample_testcase["id"]
        resp = client.post(
            f"/api/testcases/{cid}/run?environment_id={env_id}",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "running"

    @pytest.mark.asyncio
    async def test_run_testcase_not_found(self, client, admin_cookies):
        resp = client.post("/api/testcases/99999/run", cookies=admin_cookies)
        assert resp.status_code == 404
        assert "not found" in resp.json()["detail"].lower()

    @pytest.mark.skip(reason="Requires browser pool which needs Playwright MCP (import blocked)")
    @pytest.mark.asyncio
    async def test_run_testcase_with_browser_pool(self, client, admin_cookies, sample_testcase, monkeypatch):
        """覆盖 BrowserPool.is_active 为 True 的分支（lines 53-70）。"""
        from app.routers.testcase import execution as exec_module
        from core.browser_pool import BrowserPool

        async def _fake_in_browser(case_id, mgr, batch_id=None, base_url_override=None):
            return None

        monkeypatch.setattr(exec_module, "run_test_case_in_browser", _fake_in_browser)

        project_id = sample_testcase["project_id"]
        marker = object()
        BrowserPool._instances[project_id] = marker
        try:
            cid = sample_testcase["id"]
            resp = client.post(f"/api/testcases/{cid}/run", cookies=admin_cookies)
            assert resp.status_code == 200
            assert resp.json()["status"] == "running"
        finally:
            BrowserPool._instances.pop(project_id, None)


class TestRunModuleTestCases:
    """POST /api/testcases/module/{module_id}/run"""

    @pytest.mark.asyncio
    async def test_run_module_success(self, client, admin_cookies, sample_project, sample_module, monkeypatch):
        from app.routers.testcase import execution as exec_module

        async def _fake_batch(case_ids, project_id, batch_id=None, environment_id=None, init_case_ids=None, **kwargs):
            return None

        monkeypatch.setattr(exec_module, "run_batch_test_cases", _fake_batch)

        pid = sample_project["id"]
        mid = sample_module["id"]
        # 创建该模块下的用例
        client.post("/api/testcases/", json={
            "project_id": pid,
            "module_id": mid,
            "name": "模块用例A",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)
        client.post("/api/testcases/", json={
            "project_id": pid,
            "module_id": mid,
            "name": "模块用例B",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)

        resp = client.post(f"/api/testcases/module/{mid}/run", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert "batch_id" in data
        assert data["total"] == 2
        assert data["started"] == 2
        assert data["status"] == "running"

    @pytest.mark.asyncio
    async def test_run_module_no_cases(self, client, admin_cookies, sample_module):
        """模块下无用例时返回 200 + message (lines 401-402)."""
        mid = sample_module["id"]
        resp = client.post(f"/api/testcases/module/{mid}/run", cookies=admin_cookies)
        assert resp.status_code == 200
        assert "message" in resp.json()

    @pytest.mark.asyncio
    async def test_run_module_not_found(self, client, admin_cookies):
        resp = client.post("/api/testcases/module/99999/run", cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_run_module_with_env(self, client, admin_cookies, sample_module, sample_project, monkeypatch):
        from app.routers.testcase import execution as exec_module

        async def _fake_batch(case_ids, project_id, batch_id=None, environment_id=None, init_case_ids=None, **kwargs):
            return None

        monkeypatch.setattr(exec_module, "run_batch_test_cases", _fake_batch)

        mid = sample_module["id"]
        pid = sample_project["id"]
        client.post("/api/testcases/", json={
            "project_id": pid,
            "module_id": mid,
            "name": "模块用例Env",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)
        env_resp = client.post(
            f"/api/projects/{pid}/environments",
            json={"name": "MEnv", "base_url": "https://m.example.com", "browser": "chromium", "headless": True},
            cookies=admin_cookies,
        )
        assert env_resp.status_code == 200, env_resp.text
        env_id = env_resp.json()["id"]
        resp = client.post(f"/api/testcases/module/{mid}/run?environment_id={env_id}", cookies=admin_cookies)
        assert resp.status_code == 200


class TestRunProjectTestCases:
    """POST /api/testcases/project/{project_id}/run"""

    @pytest.mark.asyncio
    async def test_run_project_success(self, client, admin_cookies, sample_project, monkeypatch):
        from app.routers.testcase import execution as exec_module

        async def _fake_batch(case_ids, project_id, batch_id=None, environment_id=None, init_case_ids=None, **kwargs):
            return None

        monkeypatch.setattr(exec_module, "run_batch_test_cases", _fake_batch)

        pid = sample_project["id"]
        client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "项目用例1",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)
        client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "项目用例2",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)

        resp = client.post(f"/api/testcases/project/{pid}/run", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2
        assert data["started"] == 2
        assert data["status"] == "running"

    @pytest.mark.asyncio
    async def test_run_project_no_cases(self, client, admin_cookies, sample_project):
        """项目下无用例时返回 200 + message (lines 432-434)."""
        pid = sample_project["id"]
        resp = client.post(f"/api/testcases/project/{pid}/run", cookies=admin_cookies)
        assert resp.status_code == 200
        assert "message" in resp.json()

    @pytest.mark.asyncio
    async def test_run_project_not_found(self, client, admin_cookies):
        resp = client.post("/api/testcases/project/99999/run", cookies=admin_cookies)
        assert resp.status_code == 404


class TestBatchRunCases:
    """POST /api/testcases/batch-run"""

    @pytest.mark.asyncio
    async def test_batch_run_success(self, client, admin_cookies, sample_project, monkeypatch):
        from app.routers.testcase import execution as exec_module

        async def _fake_batch(case_ids, project_id, batch_id=None, environment_id=None, init_case_ids=None, **kwargs):
            return None

        monkeypatch.setattr(exec_module, "run_batch_test_cases", _fake_batch)

        pid = sample_project["id"]
        # 创建用例
        ids = []
        for i in range(2):
            r = client.post("/api/testcases/", json={
                "project_id": pid,
                "name": f"批运行用例{i}",
                "steps": [{"step_order": 1, "description": "步骤"}],
            }, cookies=admin_cookies)
            ids.append(r.json()["id"])

        resp = client.post("/api/testcases/batch-run", json={"case_ids": ids}, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert "batch_id" in data
        assert data["total"] == 2
        assert data["started"] == 2
        assert data["status"] == "running"

    @pytest.mark.asyncio
    async def test_batch_run_empty_case_ids(self, client, admin_cookies):
        resp = client.post("/api/testcases/batch-run", json={"case_ids": []}, cookies=admin_cookies)
        assert resp.status_code == 400
        assert "No cases" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_batch_run_no_valid_cases(self, client, admin_cookies):
        """所有 case_ids 均不存在时返回 404。"""
        resp = client.post("/api/testcases/batch-run", json={"case_ids": [99999, 99998]}, cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_batch_run_with_init_cases(self, client, admin_cookies, sample_project, monkeypatch):
        """带 init_case_ids 的批量运行 (lines 225-229)."""
        from app.routers.testcase import execution as exec_module

        async def _fake_batch(case_ids, project_id, batch_id=None, environment_id=None, init_case_ids=None, **kwargs):
            return None

        monkeypatch.setattr(exec_module, "run_batch_test_cases", _fake_batch)

        pid = sample_project["id"]
        # 创建主用例
        r1 = client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "主用例",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)
        # 创建 init 用例
        r2 = client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "初始化用例",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)
        main_id = r1.json()["id"]
        init_id = r2.json()["id"]

        resp = client.post("/api/testcases/batch-run", json={
            "case_ids": [main_id],
            "init_case_ids": [init_id],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2  # 1 主用例 + 1 init 用例

    @pytest.mark.asyncio
    async def test_batch_run_init_case_wrong_project(self, client, admin_cookies, sample_project, monkeypatch):
        """init_case_ids 跨项目时返回 400 (lines 225-229)."""
        from app.routers.testcase import execution as exec_module

        async def _fake_batch(case_ids, project_id, batch_id=None, environment_id=None, init_case_ids=None, **kwargs):
            return None

        monkeypatch.setattr(exec_module, "run_batch_test_cases", _fake_batch)

        pid = sample_project["id"]
        # 项目 A 中的主用例
        r1 = client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "项目A用例",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)
        # 创建项目 B 并在其中创建 init 用例
        proj_b = client.post("/api/projects/", json={
            "name": "项目B",
            "base_url": "https://b.example.com",
        }, cookies=admin_cookies).json()
        r2 = client.post("/api/testcases/", json={
            "project_id": proj_b["id"],
            "name": "项目B用例",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)

        resp = client.post("/api/testcases/batch-run", json={
            "case_ids": [r1.json()["id"]],
            "init_case_ids": [r2.json()["id"]],
        }, cookies=admin_cookies)
        assert resp.status_code == 400
        assert "初始化用例必须与待执行用例属于同一项目" in resp.json()["detail"]


# ── 客户端执行端点测试辅助 ──────────────────────────────────


def _stub_client_agents(monkeypatch, names):
    """让客户端执行端点看到指定的在线代理。

    ``agent_manager.register()`` 注册的会话不会被 ``get_online_agents()`` 视为在线，
    因此直接替换 ``_client`` 模块里的查询函数。
    """
    from types import SimpleNamespace

    from agent.models import AgentInfo
    from app.routers.testcase.execution import _client as client_mod

    agents = [
        AgentInfo(id=f"stub-{n}", name=n, hostname="h", ip_address="127.0.0.1")
        for n in names
    ]

    async def _fake_online():
        return list(agents)

    async def _fake_db_agent(db, agent_name=None):
        return None

    async def _fake_require_ota_agent_def(db):
        return SimpleNamespace(id=1, name="stub-execution-agent")

    monkeypatch.setattr(client_mod, "_online_agents", _fake_online)
    monkeypatch.setattr(client_mod, "_find_online_agent_in_db", _fake_db_agent)
    monkeypatch.setattr(client_mod, "_require_ota_agent_def", _fake_require_ota_agent_def)
    return agents


def _stub_agent_bridge(monkeypatch, run_id=4242):
    """避免真实下发：AgentBridge.orchestrate 与批次完成通知都换成空实现。"""
    from types import SimpleNamespace

    import core.agent_bridge as bridge_mod
    from app.services import notifications as notify_mod

    async def _fake_orchestrate(self, *args, **kwargs):
        return SimpleNamespace(id=run_id, status="running")

    async def _fake_notify(batch_id, user_id=None, **kwargs):
        return None

    monkeypatch.setattr(bridge_mod.AgentBridge, "orchestrate", _fake_orchestrate)
    monkeypatch.setattr(notify_mod, "notify_batch_completed", _fake_notify)


class TestRunTestCaseOnClient:
    """POST /api/testcases/{case_id}/run-client - 错误路径覆盖"""

    @pytest.mark.asyncio
    async def test_run_on_client_case_not_found(self, client, admin_cookies):
        resp = client.post("/api/testcases/99999/run-client", cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_run_on_client_no_agents(self, client, admin_cookies, sample_testcase):
        """无 agent 在线时返回 400 (lines 87-88)."""
        # 清理所有 agent session
        from agent.manager import agent_manager
        for aid in list(agent_manager.sessions.keys()):
            agent_manager.unregister(aid)

        resp = client.post(
            f"/api/testcases/{sample_testcase['id']}/run-client",
            cookies=admin_cookies,
        )
        assert resp.status_code == 400
        assert "agent" in resp.json()["detail"].lower()

    @pytest.mark.asyncio
    async def test_run_on_client_agent_name_not_found(self, client, admin_cookies, sample_testcase, monkeypatch):
        """指定不存在的 agent_name 时返回 400。"""
        _stub_client_agents(monkeypatch, ["RealAgent"])
        resp = client.post(
            f"/api/testcases/{sample_testcase['id']}/run-client?agent_name=Nonexistent",
            cookies=admin_cookies,
        )
        assert resp.status_code == 400
        assert "not found" in resp.json()["detail"].lower()

    @pytest.mark.asyncio
    async def test_run_on_client_no_steps(self, client, admin_cookies, sample_project, monkeypatch):
        """无步骤用例也交给 Agent 编排（步骤校验在 Agent 侧），端点返回 agent_run_id。"""
        _stub_client_agents(monkeypatch, ["AgentSteps"])
        _stub_agent_bridge(monkeypatch)

        r = client.post("/api/testcases/", json={
            "project_id": sample_project["id"],
            "name": "无步骤用例",
            "steps": [],
        }, cookies=admin_cookies)
        cid = r.json()["id"]

        resp = client.post(f"/api/testcases/{cid}/run-client", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["agent_run_id"] == 4242
        assert "executing via AI Agent" in data["message"]

    @pytest.mark.asyncio
    async def test_run_on_client_default_agent(self, client, admin_cookies, sample_testcase, monkeypatch):
        """不指定 agent_name 时使用第一个在线 agent。"""
        _stub_client_agents(monkeypatch, ["DefaultAgent"])
        _stub_agent_bridge(monkeypatch)

        resp = client.post(
            f"/api/testcases/{sample_testcase['id']}/run-client",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["agent_run_id"] == 4242
        assert "executing via AI Agent" in data["message"]
        assert "batch_id" not in data


class TestBatchRunClientEndpoint:
    """POST /api/testcases/batch-run-client - 错误路径覆盖"""

    @pytest.mark.asyncio
    async def test_batch_run_client_no_agents(self, client, admin_cookies, sample_project):
        """无 agent 在线时返回 400 (lines 250-252)."""
        from agent.manager import agent_manager
        for aid in list(agent_manager.sessions.keys()):
            agent_manager.unregister(aid)

        r = client.post("/api/testcases/", json={
            "project_id": sample_project["id"],
            "name": "用例A",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)

        resp = client.post("/api/testcases/batch-run-client", json={
            "case_ids": [r.json()["id"]],
        }, cookies=admin_cookies)
        assert resp.status_code == 400
        assert "agent" in resp.json()["detail"].lower()

    @pytest.mark.asyncio
    async def test_batch_run_client_empty_case_ids(self, client, admin_cookies):
        """空 case_ids 列表时返回 400 (lines 263-264)."""
        from agent.manager import agent_manager
        from agent.models import AgentRegistration

        reg = AgentRegistration(
            name="BatchAgent", hostname="h", ip_address="127.0.0.1",
            capabilities=["playwright"],
        )
        agent_manager.register("batch-1", reg, lambda *a, **k: None)
        try:
            resp = client.post("/api/testcases/batch-run-client", json={
                "case_ids": [],
            }, cookies=admin_cookies)
            assert resp.status_code == 400
        finally:
            agent_manager.unregister("batch-1")

    @pytest.mark.asyncio
    async def test_batch_run_client_no_valid_cases(self, client, admin_cookies, monkeypatch):
        """所有 case_ids 都无效时返回 400。"""
        _stub_client_agents(monkeypatch, ["BatchAgent2"])
        resp = client.post("/api/testcases/batch-run-client", json={
            "case_ids": [99999, 99998],
        }, cookies=admin_cookies)
        assert resp.status_code == 400
        assert "用例不存在" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_batch_run_client_agent_name_not_found(self, client, admin_cookies, sample_project, monkeypatch):
        """指定不存在的 agent_name 时返回 400。"""
        _stub_client_agents(monkeypatch, ["ExistsAgent"])
        r = client.post("/api/testcases/", json={
            "project_id": sample_project["id"],
            "name": "用例B",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)

        resp = client.post("/api/testcases/batch-run-client", json={
            "case_ids": [r.json()["id"]],
            "agent_name": "Ghost",
        }, cookies=admin_cookies)
        assert resp.status_code == 400
        assert "not found" in resp.json()["detail"].lower()

    @pytest.mark.asyncio
    async def test_batch_run_client_default_agent(self, client, admin_cookies, sample_project, monkeypatch):
        """不指定 agent_name 时使用第一个在线 agent。"""
        _stub_client_agents(monkeypatch, ["FirstAgent"])
        _stub_agent_bridge(monkeypatch)
        r = client.post("/api/testcases/", json={
            "project_id": sample_project["id"],
            "name": "用例C",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)

        resp = client.post("/api/testcases/batch-run-client", json={
            "case_ids": [r.json()["id"]],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert "batch_id" in data
        assert "FirstAgent" in data["message"]
        await asyncio.sleep(0.3)  # 让后台批次任务跑完，避免跨用例残留

    @pytest.mark.asyncio
    async def test_batch_run_client_with_init_cases(self, client, admin_cookies, sample_project, monkeypatch):
        """带 init_case_ids 的批量客户端运行。"""
        _stub_client_agents(monkeypatch, ["InitAgent"])
        _stub_agent_bridge(monkeypatch)
        pid = sample_project["id"]
        r1 = client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "主用例1",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)
        r2 = client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "初始化用例1",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)

        resp = client.post("/api/testcases/batch-run-client", json={
            "case_ids": [r1.json()["id"]],
            "init_case_ids": [r2.json()["id"]],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert "batch_id" in resp.json()
        await asyncio.sleep(0.3)  # 让后台批次任务跑完，避免跨用例残留


# ── 批量操作（副本/移动） ─────────────────────────────────

class TestBatchCopy:
    """POST /api/testcases/batch-copy"""

    @pytest.mark.asyncio
    async def test_batch_copy_success(self, client, admin_cookies, sample_project, sample_testcase):
        resp = client.post("/api/testcases/batch-copy", json={
            "case_ids": [sample_testcase["id"]],
            "project_id": sample_project["id"],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["copied"] == 1

    @pytest.mark.asyncio
    async def test_batch_copy_nonexistent_target_project(self, client, admin_cookies, sample_testcase):
        resp = client.post("/api/testcases/batch-copy", json={
            "case_ids": [sample_testcase["id"]],
            "project_id": 99999,
        }, cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_batch_copy_no_auth(self, client, sample_project, sample_testcase):
        client.cookies.clear()
        resp = client.post("/api/testcases/batch-copy", json={
            "case_ids": [sample_testcase["id"]],
            "project_id": sample_project["id"],
        })
        assert resp.status_code == 401


class TestBatchMove:
    """POST /api/testcases/batch-move"""

    @pytest.mark.asyncio
    async def test_batch_move_to_other_project(self, client, admin_cookies, sample_project):
        c1 = client.post("/api/testcases/", json={
            "project_id": sample_project["id"], "name": "待移动",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies).json()
        p2 = client.post("/api/projects/", json={
            "name": "目标项目", "base_url": "https://tgt.com",
            "browser": "chromium", "headless": True,
        }, cookies=admin_cookies).json()
        resp = client.post("/api/testcases/batch-move", json={
            "case_ids": [c1["id"]], "project_id": p2["id"],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["moved"] == 1

    @pytest.mark.asyncio
    async def test_batch_move_same_project(self, client, admin_cookies, sample_project, sample_testcase):
        resp = client.post("/api/testcases/batch-move", json={
            "case_ids": [sample_testcase["id"]],
            "project_id": sample_project["id"],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["moved"] == 1


# ── 调试执行 ──────────────────────────────────────────────

class TestRunDebug:
    """POST /api/testcases/{id}/run-debug"""

    @pytest.mark.asyncio
    async def test_run_debug_success(self, client, admin_cookies, sample_testcase):
        resp = client.post(f"/api/testcases/{sample_testcase['id']}/run-debug", json={},
                           cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "debug_running"
        assert "batch_id" in data
        assert "run_id" in data

    @pytest.mark.asyncio
    async def test_run_debug_not_found(self, client, admin_cookies):
        resp = client.post("/api/testcases/99999/run-debug", json={}, cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_run_debug_no_auth(self, client, sample_testcase):
        client.cookies.clear()
        resp = client.post(f"/api/testcases/{sample_testcase['id']}/run-debug", json={})
        assert resp.status_code == 401


# ── 导入导出 ──────────────────────────────────────────────

class TestImport:
    """POST /api/testcases/import"""

    @pytest.mark.asyncio
    async def test_import_xlsx(self, client, admin_cookies, sample_project):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(["用例名称", "模块", "步骤序号", "步骤描述", "预期结果", "优先级", "标签"])
        ws.append(["导入用例A", "", "1", "打开页面", "成功", "medium", ""])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        resp = client.post(
            f"/api/testcases/import?project_id={sample_project['id']}",
            files={"file": ("cases.xlsx", buf,
                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        assert resp.json()["created"] >= 1

    @pytest.mark.asyncio
    async def test_import_not_xlsx(self, client, admin_cookies, sample_project):
        resp = client.post(
            f"/api/testcases/import?project_id={sample_project['id']}",
            files={"file": ("test.txt", b"not an xlsx", "text/plain")},
            cookies=admin_cookies,
        )
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_import_no_auth(self, client, sample_project):
        client.cookies.clear()
        buf = io.BytesIO(b"dummy")
        resp = client.post(
            f"/api/testcases/import?project_id={sample_project['id']}",
            files={"file": ("c.xlsx", buf, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert resp.status_code == 401


class TestExport:
    """GET /api/testcases/export"""

    @pytest.mark.asyncio
    async def test_export_xlsx(self, client, admin_cookies, sample_project):
        client.post("/api/testcases/", json={
            "project_id": sample_project["id"], "name": "导出用例",
        }, cookies=admin_cookies)
        resp = client.get(f"/api/testcases/export?project_id={sample_project['id']}",
                          cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.headers["content-type"] == (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )

    @pytest.mark.asyncio
    async def test_export_no_auth(self, client, sample_project):
        client.cookies.clear()
        resp = client.get(f"/api/testcases/export?project_id={sample_project['id']}")
        assert resp.status_code == 401
