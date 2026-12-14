# tests/contract/test_project_permissions.py
"""项目级权限契约测试 — 验证 tester 只能访问已分配项目，admin 全通。"""
import pytest


# ==================== helper ====================

def _set_tester_project_ids(db, tester_user, project_ids):
    """辅助函数：直接更新测试员用户的 project_ids 字段。"""
    tester_user.project_ids = project_ids
    db.commit()
    db.refresh(tester_user)


# ==================== fixture: 自动清理 project_ids ====================

@pytest.fixture(autouse=True)
def _reset_tester_project_ids(db, tester_user):
    """每个测试后恢复测试员的 project_ids 为 None，避免交叉影响。"""
    yield
    tester_user.project_ids = None
    db.commit()
    db.refresh(tester_user)


# ==================== 测试类 ====================


class TestAdminFullAccess:
    """管理员始终可查看所有项目，不受 project_ids 影响。"""

    def test_admin_sees_all_projects(self, client, admin_cookies, sample_project):
        """管理员 GET /api/projects/ 应返回所有项目（含 sample_project）。"""
        resp = client.get("/api/projects/", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        assert len(data) >= 1
        ids = [p["id"] for p in data]
        assert sample_project["id"] in ids

    def test_admin_unaffected_by_project_ids(
        self, client, admin_cookies, admin_user, db, sample_project
    ):
        """管理员 project_ids=[] 时仍应看到所有项目。"""
        _set_tester_project_ids(db, admin_user, [])
        resp = client.get("/api/projects/", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        assert len(data) >= 1
        ids = [p["id"] for p in data]
        assert sample_project["id"] in ids


class TestTesterProjectFiltering:
    """测试员项目列表过滤。"""

    def test_tester_with_project_ids_sees_filtered(
        self, client, tester_cookies, db, tester_user, sample_project
    ):
        """tester project_ids=[sample_project_id] 时，列表仅返回已分配项目。"""
        _set_tester_project_ids(db, tester_user, [sample_project["id"]])

        resp = client.get("/api/projects/", cookies=tester_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        assert len(data) >= 1
        ids = [p["id"] for p in data]
        assert sample_project["id"] in ids
        assert all(pid == sample_project["id"] for pid in ids), (
            f"tester 不应看到未分配项目, got ids: {ids}"
        )

    def test_tester_with_empty_project_ids_sees_nothing(
        self, client, tester_cookies, db, tester_user
    ):
        """tester project_ids=[] 时列表返回空。"""
        _set_tester_project_ids(db, tester_user, [])

        resp = client.get("/api/projects/", cookies=tester_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data == []

    def test_tester_with_null_project_ids_sees_nothing(
        self, client, tester_cookies, db, tester_user
    ):
        """tester project_ids=None 时与[]等效，列表返回空（None↔空列表语义）。"""
        # fixture 已恢复为 None，直接验证
        assert tester_user.project_ids is None
        resp = client.get("/api/projects/", cookies=tester_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data == [], (
            f"tester with project_ids=None 应看不到任何项目, got: {data}"
        )


class TestTesterProjectAccess:
    """测试员对单个项目的访问控制。"""

    def test_tester_can_access_assigned_project(
        self, client, tester_cookies, db, tester_user, sample_project
    ):
        """tester 可访问已分配项目。"""
        _set_tester_project_ids(db, tester_user, [sample_project["id"]])

        resp = client.get(
            f"/api/projects/{sample_project['id']}", cookies=tester_cookies
        )
        assert resp.status_code == 200
        assert resp.json()["id"] == sample_project["id"]

    def test_tester_denied_access_to_other_project(
        self, client, tester_cookies, db, tester_user, admin_cookies
    ):
        """tester 无法访问未分配项目 → 404。"""
        # 创建一个不在 tester project_ids 中的项目
        other = client.post(
            "/api/projects/",
            json={"name": "未分配项目"},
            cookies=admin_cookies,
        )
        assert other.status_code == 200
        other_id = other.json()["id"]

        _set_tester_project_ids(db, tester_user, [])  # 空列表，无任何权限

        resp = client.get(f"/api/projects/{other_id}", cookies=tester_cookies)
        assert resp.status_code == 404


class TestTesterModuleAccess:
    """测试员对模块列表的访问控制。"""

    def test_tester_can_access_module_list(
        self, client, tester_cookies, db, tester_user, sample_project, sample_module
    ):
        """tester 可访问已分配项目的模块列表。"""
        _set_tester_project_ids(db, tester_user, [sample_project["id"]])

        resp = client.get(
            f"/api/projects/{sample_project['id']}/modules",
            cookies=tester_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        module_ids = [m["id"] for m in data]
        assert sample_module["id"] in module_ids

    def test_tester_denied_module_list(
        self, client, tester_cookies, db, tester_user, admin_cookies
    ):
        """tester 无法访问未分配项目的模块列表 → 404。"""
        other = client.post(
            "/api/projects/",
            json={"name": "禁止项目"},
            cookies=admin_cookies,
        )
        assert other.status_code == 200
        other_id = other.json()["id"]

        _set_tester_project_ids(db, tester_user, [])

        resp = client.get(
            f"/api/projects/{other_id}/modules", cookies=tester_cookies
        )
        assert resp.status_code == 404


class TestTesterReportBatchFiltering:
    """报告批次的权限过滤。"""

    def test_tester_batches_filtered_by_project_ids(
        self, client, tester_cookies, db, tester_user, sample_project
    ):
        """tester GET /api/reports/batches 应只返回已分配项目的批次。"""
        _set_tester_project_ids(db, tester_user, [sample_project["id"]])

        resp = client.get("/api/reports/batches", cookies=tester_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert "items" in data
        # 所有返回的批次应属于 sample_project
        for item in data["items"]:
            assert item["project_id"] == sample_project["id"]


class TestTesterTestCaseSearch:
    """测试用例搜索的权限过滤。"""

    def test_tester_search_unassigned_project_denied(
        self, client, tester_cookies, db, tester_user, admin_cookies
    ):
        """tester 在未分配项目中搜索 → 404。"""
        other = client.post(
            "/api/projects/",
            json={"name": "搜索禁止项目"},
            cookies=admin_cookies,
        )
        assert other.status_code == 200
        other_id = other.json()["id"]

        _set_tester_project_ids(db, tester_user, [])

        resp = client.get(
            f"/api/testcases/search?project_id={other_id}&q=test",
            cookies=tester_cookies,
        )
        assert resp.status_code == 404

    def test_tester_search_assigned_project_ok(
        self, client, tester_cookies, db, tester_user, sample_project
    ):
        """tester 在已分配项目中搜索 → 200。"""
        _set_tester_project_ids(db, tester_user, [sample_project["id"]])

        resp = client.get(
            f"/api/testcases/search?project_id={sample_project['id']}&q=",
            cookies=tester_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "items" in data


class TestUserProjectIdsAPI:
    """用户 CRUD 中的 project_ids 字段测试。"""

    def test_user_update_project_ids(
        self, client, admin_cookies, tester_user, db
    ):
        """PUT /api/users/{id} 更新 project_ids → 200，验证持久化。"""
        new_ids = [42, 99]
        resp = client.put(
            f"/api/users/{tester_user.id}",
            json={"project_ids": new_ids},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["project_ids"] == new_ids

        # 验证持久化
        db.refresh(tester_user)
        assert tester_user.project_ids == new_ids

    @pytest.mark.asyncio
    async def test_user_create_with_project_ids(
        self, client, admin_cookies, db
    ):
        """POST /api/users 创建用户时提供 project_ids → 200，验证存储。"""
        resp = client.post(
            "/api/users/",
            json={
                "username": "limited_tester",
                "password": "Limited@2024",
                "role": "tester",
                "project_ids": [7, 8, 9],
            },
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["project_ids"] == [7, 8, 9]
        assert data["username"] == "limited_tester"

        # 验证持久化
        from sqlalchemy import select
        from app import db_models
        result = await db.execute(
            select(db_models.User).where(db_models.User.username == "limited_tester")
        )
        user = result.scalar_one_or_none()
        assert user is not None
        assert user.project_ids == [7, 8, 9]
