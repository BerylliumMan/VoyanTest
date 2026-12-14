# tests/contract/test_scheduler_api.py
"""定时任务 API 契约测试 — 列表 / 创建 / 更新 / 切换 / 删除。"""
import pytest
import pytest_asyncio
from app import crud, db_models, models


MINIMAL_SCHEDULE = {"name": "每日任务", "cron_expression": "0 9 * * *", "task_type": "testcase", "target_id": 1}



@pytest_asyncio.fixture(autouse=True)
async def _seed_schedule_target(db):
    """031 起创建/更新定时任务会校验目标存在性（scheduler_router._validate_target）。

    本模块的用例固定使用 ``task_type="testcase"`` / ``target_id=1``，因此显式预置
    id=1 的项目与用例，避免 404「目标不存在」。
    """
    from app import db_models

    project = db_models.Project(id=1, name="调度目标项目")
    db.add(project)
    await db.flush()
    case = db_models.TestCase(id=1, project_id=1, name="调度目标用例", project_case_number=1)
    db.add(case)
    await db.commit()
    yield

class TestListSchedules:
    """GET /api/schedules"""

    @pytest.mark.asyncio
    async def test_empty(self, client, admin_cookies):
        resp = client.get("/api/schedules", cookies=admin_cookies)
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    @pytest.mark.asyncio
    async def test_with_data(self, client, admin_cookies, db):
        await crud.create_scheduled_task(db, **MINIMAL_SCHEDULE, enabled=True)
        resp = client.get("/api/schedules", cookies=admin_cookies)
        assert resp.status_code == 200
        assert len(resp.json()) >= 1

    @pytest.mark.asyncio
    async def test_unauthenticated(self, client):
        resp = client.get("/api/schedules")
        assert resp.status_code == 401


class TestCreateSchedule:
    """POST /api/schedules"""

    @pytest.mark.asyncio
    async def test_success(self, client, admin_cookies):
        resp = client.post("/api/schedules", json=MINIMAL_SCHEDULE, cookies=admin_cookies)
        assert resp.status_code in (200, 201)
        assert resp.json()["name"] == "每日任务"

    @pytest.mark.asyncio
    async def test_invalid_cron(self, client, admin_cookies):
        resp = client.post("/api/schedules", json={**MINIMAL_SCHEDULE, "cron_expression": "bad"}, cookies=admin_cookies)
        assert resp.status_code == 400


class TestUpdateSchedule:
    """PUT /api/schedules/{id}"""

    @pytest.mark.asyncio
    async def test_success(self, client, admin_cookies):
        resp = client.post("/api/schedules", json=MINIMAL_SCHEDULE, cookies=admin_cookies)
        sid = resp.json()["id"]
        resp2 = client.put(f"/api/schedules/{sid}", json={"name": "已更新"}, cookies=admin_cookies)
        assert resp2.status_code == 200
        assert resp2.json()["name"] == "已更新"

    @pytest.mark.asyncio
    async def test_not_found(self, client, admin_cookies):
        resp = client.put("/api/schedules/99999", json={"name": "不存在"}, cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_partial_update(self, client, admin_cookies):
        resp = client.post("/api/schedules", json=MINIMAL_SCHEDULE, cookies=admin_cookies)
        sid = resp.json()["id"]
        orig_cron = resp.json()["cron_expression"]
        resp2 = client.put(f"/api/schedules/{sid}", json={"name": "部分更新"}, cookies=admin_cookies)
        assert resp2.status_code == 200
        assert resp2.json()["cron_expression"] == orig_cron


class TestToggleSchedule:
    """PUT /api/schedules/{id}/toggle"""

    @pytest.mark.asyncio
    async def test_toggle_off(self, client, admin_cookies):
        resp = client.post("/api/schedules", json=MINIMAL_SCHEDULE, cookies=admin_cookies)
        sid = resp.json()["id"]
        resp2 = client.put(f"/api/schedules/{sid}/toggle", cookies=admin_cookies)
        assert resp2.status_code == 200
        assert resp2.json()["enabled"] is False

    @pytest.mark.asyncio
    async def test_toggle_on(self, client, admin_cookies):
        resp = client.post("/api/schedules", json={**MINIMAL_SCHEDULE, "enabled": False}, cookies=admin_cookies)
        sid = resp.json()["id"]
        resp2 = client.put(f"/api/schedules/{sid}/toggle", cookies=admin_cookies)
        assert resp2.status_code == 200
        assert resp2.json()["enabled"] is True

    @pytest.mark.asyncio
    async def test_not_found(self, client, admin_cookies):
        resp = client.put("/api/schedules/99999/toggle", cookies=admin_cookies)
        assert resp.status_code == 404


class TestDeleteSchedule:
    """DELETE /api/schedules/{id}"""

    @pytest.mark.asyncio
    async def test_success(self, client, admin_cookies):
        resp = client.post("/api/schedules", json=MINIMAL_SCHEDULE, cookies=admin_cookies)
        sid = resp.json()["id"]
        resp2 = client.delete(f"/api/schedules/{sid}", cookies=admin_cookies)
        assert resp2.status_code == 200

    @pytest.mark.asyncio
    async def test_not_found(self, client, admin_cookies):
        resp = client.delete("/api/schedules/99999", cookies=admin_cookies)
        assert resp.status_code == 404
