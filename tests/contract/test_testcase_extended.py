# tests/contract/test_testcase_extended.py
"""测试用例扩展契约测试。"""
import io

import pytest

pytestmark = pytest.mark.contract


# ── CRUD (≈6 tests) ──────────────────────────────────────

class TestCreateWithSteps:
    """POST /api/testcases/ — 创建带步骤的用例"""

    @pytest.mark.asyncio
    async def test_create_with_steps(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "带步骤用例",
            "steps": [
                {"step_order": 1, "description": "步骤一", "parsed_result": "url_contains:home"},
                {"step_order": 2, "description": "步骤二", "parsed_result": "text_visible:登录成功"},
                {"step_order": 3, "description": "步骤三", "parsed_result": "url_contains:dashboard"},
            ],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "带步骤用例"
        assert len(data["steps"]) == 3
        for step in data["steps"]:
            assert "step_order" in step
            assert "description" in step


class TestGetTestCase:
    """GET /api/testcases/{case_id}"""

    @pytest.mark.asyncio
    async def test_get_case_not_found(self, client, admin_cookies):
        resp = client.get("/api/testcases/99999", cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_get_case_with_steps(self, client, admin_cookies, sample_testcase):
        cid = sample_testcase["id"]
        resp = client.get(f"/api/testcases/{cid}", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert "steps" in data
        assert len(data["steps"]) >= 1
        # 验证 parsed_result 被正确返回
        assert data["steps"][0]["parsed_result"] == "url_contains:example"


class TestUpdateTestCase:
    """PUT /api/testcases/{case_id}"""

    @pytest.mark.asyncio
    async def test_update_case_rename(self, client, admin_cookies, sample_testcase):
        cid = sample_testcase["id"]
        resp = client.put(f"/api/testcases/{cid}", json={
            "name": "重命名用例",
            "steps": [{"step_order": 1, "description": "新步骤"}],
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["name"] == "重命名用例"

        # 通过 GET 验证持久化
        get_resp = client.get(f"/api/testcases/{cid}", cookies=admin_cookies)
        assert get_resp.json()["name"] == "重命名用例"


class TestDeleteTestCase:
    """DELETE /api/testcases/{case_id}"""

    @pytest.mark.asyncio
    async def test_delete_testcase(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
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
    async def test_delete_nonexistent(self, client, admin_cookies):
        resp = client.delete("/api/testcases/99999", cookies=admin_cookies)
        assert resp.status_code == 404


# ── 搜索与分页 (≈4 tests) ────────────────────────────────

class TestSearchAndPagination:
    """GET /api/testcases/search + module/project 分页"""

    @pytest.mark.asyncio
    async def test_search_by_name(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        # 创建具有唯一名称的用例
        client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "UniqueSearchNameXYZ",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)

        resp = client.get(
            f"/api/testcases/search?project_id={pid}&q=UniqueSearchNameXYZ",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_items"] >= 1
        assert any("UniqueSearchNameXYZ" in item["name"] for item in data["items"])

    @pytest.mark.asyncio
    async def test_search_by_module(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        mod = client.post(
            f"/api/projects/{pid}/modules",
            json={"project_id": pid, "name": "SearchModule"},
            cookies=admin_cookies,
        ).json()
        client.post("/api/testcases/", json={
            "project_id": pid,
            "module_id": mod["id"],
            "name": "ModuleSpecificCase",
            "steps": [{"step_order": 1, "description": "步骤"}],
        }, cookies=admin_cookies)

        resp = client.get(
            f"/api/testcases/search?project_id={pid}&q=ModuleSpecificCase",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        items = resp.json()["items"]
        # 所有搜索结果应属于该模块
        for item in items:
            assert item["module_id"] == mod["id"]

    @pytest.mark.asyncio
    async def test_module_pagination(self, client, admin_cookies, sample_project, sample_module):
        mid = sample_module["id"]
        pid = sample_project["id"]
        # 在模块下创建 25 个用例
        for i in range(25):
            client.post("/api/testcases/", json={
                "project_id": pid,
                "module_id": mid,
                "name": f"ModPagingCase{i}",
                "steps": [{"step_order": 1, "description": f"步骤{i}"}],
            }, cookies=admin_cookies)

        # 第 2 页 size=20 应返回 5 条
        resp = client.get(
            f"/api/testcases/module/{mid}/testcases?page=2&size=20",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_items"] >= 25
        assert len(data["items"]) == 5
        assert data["page"] == 2
        assert data["size"] == 20

    @pytest.mark.asyncio
    async def test_project_pagination(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        # 在项目下创建 25 个用例
        for i in range(25):
            client.post("/api/testcases/", json={
                "project_id": pid,
                "name": f"ProjPagingCase{i}",
                "steps": [{"step_order": 1, "description": f"步骤{i}"}],
            }, cookies=admin_cookies)

        resp = client.get(
            f"/api/testcases/project/{pid}/testcases?page=2&size=20",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_items"] >= 25
        assert len(data["items"]) == 5
        assert data["page"] == 2


# ── 初始化用例 (≈3 tests) ────────────────────────────────

class TestInitCases:
    """GET /api/testcases/init-cases & toggle-init"""

    @pytest.mark.asyncio
    async def test_toggle_init(self, client, admin_cookies, sample_testcase, sample_project):
        cid = sample_testcase["id"]
        pid = sample_project["id"]

        # 标记为 init
        toggle_resp = client.put(
            f"/api/testcases/{cid}/toggle-init",
            json={"is_init": True},
            cookies=admin_cookies,
        )
        assert toggle_resp.status_code == 200
        assert toggle_resp.json()["is_init"] is True

        # GET init-cases 返回它
        init_list = client.get(
            f"/api/testcases/init-cases?project_id={pid}",
            cookies=admin_cookies,
        )
        assert init_list.status_code == 200
        assert any(c["id"] == cid for c in init_list.json())

    @pytest.mark.asyncio
    async def test_init_cases_list(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        # 创建 2 个用例并标记为 init
        ids = []
        for i in range(2):
            r = client.post("/api/testcases/", json={
                "project_id": pid,
                "name": f"InitCase{i}",
                "steps": [{"step_order": 1, "description": f"步骤{i}"}],
            }, cookies=admin_cookies)
            cid = r.json()["id"]
            ids.append(cid)
            client.put(
                f"/api/testcases/{cid}/toggle-init",
                json={"is_init": True},
                cookies=admin_cookies,
            )

        resp = client.get(
            f"/api/testcases/init-cases?project_id={pid}",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        items = resp.json()
        assert len(items) == 2
        assert all(c["id"] in ids for c in items)

    @pytest.mark.asyncio
    async def test_init_cases_empty(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.get(
            f"/api/testcases/init-cases?project_id={pid}",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        assert resp.json() == []


# ── 批量操作 (≈3 tests) ──────────────────────────────────

class TestBatchOperations:
    """POST /api/testcases/batch-move & batch-copy"""

    @pytest.mark.asyncio
    async def test_batch_move(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        # 创建目标模块
        mod_resp = client.post(
            f"/api/projects/{pid}/modules",
            json={"project_id": pid, "name": "TargetModule"},
            cookies=admin_cookies,
        )
        target_mod = mod_resp.json()

        # 创建 2 个用例
        case_ids = []
        for i in range(2):
            r = client.post("/api/testcases/", json={
                "project_id": pid,
                "name": f"MoveCase{i}",
                "steps": [{"step_order": 1, "description": f"步骤{i}"}],
            }, cookies=admin_cookies)
            case_ids.append(r.json()["id"])

        # 移动到目标模块
        move_resp = client.post("/api/testcases/batch-move", json={
            "case_ids": case_ids,
            "project_id": pid,
            "module_id": target_mod["id"],
        }, cookies=admin_cookies)
        assert move_resp.status_code == 200
        assert move_resp.json()["moved"] == 2

        # 验证两个用例都已移动
        for cid in case_ids:
            get_resp = client.get(f"/api/testcases/{cid}", cookies=admin_cookies)
            assert get_resp.json()["module_id"] == target_mod["id"]

    @pytest.mark.asyncio
    async def test_batch_copy(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        r = client.post("/api/testcases/", json={
            "project_id": pid,
            "name": "OriginalCase",
            "steps": [{"step_order": 1, "description": "原始步骤"}],
        }, cookies=admin_cookies)
        cid = r.json()["id"]

        copy_resp = client.post("/api/testcases/batch-copy", json={
            "case_ids": [cid],
            "project_id": pid,
        }, cookies=admin_cookies)
        assert copy_resp.status_code == 200
        assert copy_resp.json()["copied"] == 1

        # 原始用例仍在
        orig = client.get(f"/api/testcases/{cid}", cookies=admin_cookies)
        assert orig.status_code == 200
        assert orig.json()["name"] == "OriginalCase"

        # 副本存在
        proj_list = client.get(
            f"/api/testcases/project/{pid}/testcases",
            cookies=admin_cookies,
        )
        items = proj_list.json()["items"]
        assert any(c["name"] == "OriginalCase (副本)" for c in items)

    @pytest.mark.asyncio
    async def test_batch_copy_nonexistent_module(self, client, admin_cookies, sample_project, sample_testcase):
        pid = sample_project["id"]
        resp = client.post("/api/testcases/batch-copy", json={
            "case_ids": [sample_testcase["id"]],
            "project_id": pid,
            "module_id": 99999,
        }, cookies=admin_cookies)
        assert resp.status_code == 404


# ── 导入/导出 (≈2 tests) ─────────────────────────────────

class TestImportExport:
    """GET /api/testcases/export & POST /api/testcases/import"""

    @pytest.mark.asyncio
    async def test_export_returns_xlsx(self, client, admin_cookies, sample_project, sample_testcase):
        pid = sample_project["id"]
        resp = client.get(
            f"/api/testcases/export?project_id={pid}",
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    @pytest.mark.asyncio
    async def test_import_invalid_file(self, client, admin_cookies, sample_project):
        pid = sample_project["id"]
        resp = client.post(
            "/api/testcases/import",
            params={"project_id": pid},
            files={"file": ("test.txt", io.BytesIO(b"this is not an xlsx file"), "text/plain")},
            cookies=admin_cookies,
        )
        assert resp.status_code == 400


# ── 预览计划 (≈2 tests) ──────────────────────────────────

class TestPreviewPlan:
    """POST /api/testcases/preview-plan"""

    @pytest.mark.asyncio
    async def test_preview_plan_with_case_id(self, client, admin_cookies, sample_testcase):
        cid = sample_testcase["id"]
        resp = client.post(
            "/api/testcases/preview-plan",
            json={"case_id": cid},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["case_id"] == cid
        assert data["case_name"] == "Test Case"
        assert len(data["plan"]) >= 1
        assert data["total_estimated_actions"] >= 1

    @pytest.mark.asyncio
    async def test_preview_plan_invalid_case_id(self, client, admin_cookies):
        resp = client.post(
            "/api/testcases/preview-plan",
            json={"case_id": 99999},
            cookies=admin_cookies,
        )
        assert resp.status_code == 404
