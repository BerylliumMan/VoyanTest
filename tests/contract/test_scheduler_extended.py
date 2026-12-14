# tests/contract/test_scheduler_extended.py
"""定时任务 API 扩展契约测试 — 创建 / 无效 cron / 切换 / 删除。"""
from __future__ import annotations

import pytest
import pytest_asyncio


pytestmark = pytest.mark.contract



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

class TestCreateScheduleExtended:
    """POST /api/schedules — 扩展场景"""

    @pytest.mark.asyncio
    async def test_create_schedule(self, client, admin_cookies):
        """创建有效定时任务 → 200。"""
        resp = client.post("/api/schedules", json={
            "name": "Nightly Backup",
            "cron_expression": "0 2 * * *",
            "task_type": "testcase",
            "target_id": 1,
            "description": "每日备份",
        }, cookies=admin_cookies)
        assert resp.status_code in (200, 201)
        data = resp.json()
        assert data["name"] == "Nightly Backup"
        assert data["cron_expression"] == "0 2 * * *"
        assert data["enabled"] is True

    @pytest.mark.asyncio
    async def test_invalid_cron_rejected(self, client, admin_cookies):
        """无效 cron 表达式 → 400。"""
        resp = client.post("/api/schedules", json={
            "name": "Bad Cron",
            "cron_expression": "invalid-cron-string",
            "task_type": "testcase",
            "target_id": 1,
        }, cookies=admin_cookies)
        assert resp.status_code == 400
        assert "Invalid cron" in resp.json().get("detail", "")

    @pytest.mark.asyncio
    async def test_create_schedule_tester_forbidden(self, client, tester_cookies):
        """tester 无权创建定时任务。"""
        resp = client.post("/api/schedules", json={
            "name": "Tester Schedule",
            "cron_expression": "0 9 * * *",
            "task_type": "testcase",
            "target_id": 1,
        }, cookies=tester_cookies)
        assert resp.status_code == 403


class TestToggleScheduleExtended:
    """PUT /api/schedules/{id}/toggle"""

    @pytest.mark.asyncio
    async def test_toggle_schedule(self, client, admin_cookies):
        """创建 → toggle → enabled 状态翻转。"""
        create_resp = client.post("/api/schedules", json={
            "name": "Toggle Test",
            "cron_expression": "0 9 * * *",
            "task_type": "testcase",
            "target_id": 1,
        }, cookies=admin_cookies)
        assert create_resp.status_code in (200, 201)
        sid = create_resp.json()["id"]

        # Toggle off
        off = client.put(f"/api/schedules/{sid}/toggle", cookies=admin_cookies)
        assert off.status_code == 200
        assert off.json()["enabled"] is False

        # Toggle back on
        on = client.put(f"/api/schedules/{sid}/toggle", cookies=admin_cookies)
        assert on.status_code == 200
        assert on.json()["enabled"] is True

    @pytest.mark.asyncio
    async def test_toggle_nonexistent(self, client, admin_cookies):
        """不存在的定时任务 → 404。"""
        resp = client.put("/api/schedules/99999/toggle", cookies=admin_cookies)
        assert resp.status_code == 404


class TestDeleteScheduleExtended:
    """DELETE /api/schedules/{id}"""

    @pytest.mark.asyncio
    async def test_delete_schedule(self, client, admin_cookies):
        """创建 → 删除 → 200。"""
        create_resp = client.post("/api/schedules", json={
            "name": "Delete Me",
            "cron_expression": "0 9 * * *",
            "task_type": "testcase",
            "target_id": 1,
        }, cookies=admin_cookies)
        assert create_resp.status_code in (200, 201)
        sid = create_resp.json()["id"]

        del_resp = client.delete(f"/api/schedules/{sid}", cookies=admin_cookies)
        assert del_resp.status_code == 200
