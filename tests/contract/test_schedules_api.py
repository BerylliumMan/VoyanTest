"""Tests for app/routers/scheduler_router.py — schedule CRUD API + toggle endpoint."""
import pytest
import pytest_asyncio
from sqlalchemy.exc import SQLAlchemyError


def _create_schedule(client, admin_cookies, data):
    return client.post("/api/schedules", json=data, cookies=admin_cookies)


def _fail_route_commit(session, message="simulated commit failure"):
    """替换 session.commit：让认证依赖的 commit 成功，路由内的 commit 抛异常。"""
    state = {"calls": 0, "original": session.commit}

    def _flaky(*args, **kwargs):
        state["calls"] += 1
        if state["calls"] >= 2:
            raise SQLAlchemyError(message)
        return state["original"](*args, **kwargs)

    return _flaky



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
    @pytest.mark.asyncio
    async def test_empty(self, client, admin_cookies):
        resp = client.get("/api/schedules", cookies=admin_cookies)
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    @pytest.mark.asyncio
    async def test_with_data(self, client, admin_cookies):
        _create_schedule(client, admin_cookies, {
            "name": "Daily", "cron_expression": "0 9 * * *",
            "task_type": "testcase", "target_id": 1,
        })
        resp = client.get("/api/schedules", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) >= 1


class TestCreateSchedule:
    @pytest.mark.asyncio
    async def test_valid_cron(self, client, admin_cookies):
        resp = _create_schedule(client, admin_cookies, {
            "name": "Hourly", "cron_expression": "0 * * * *",
            "task_type": "testcase", "target_id": 1,
        })
        assert resp.status_code in (200, 201)
        assert resp.json()["name"] == "Hourly"

    @pytest.mark.asyncio
    async def test_invalid_cron(self, client, admin_cookies):
        resp = _create_schedule(client, admin_cookies, {
            "name": "Bad", "cron_expression": "not-a-cron",
            "task_type": "testcase", "target_id": 1,
        })
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_commit_failure(self, client, admin_cookies, db, monkeypatch):
        monkeypatch.setattr(db, "commit", _fail_route_commit(db, "db down"))
        resp = _create_schedule(client, admin_cookies, {
            "name": "Boom", "cron_expression": "0 * * * *",
            "task_type": "testcase", "target_id": 1,
        })
        assert resp.status_code == 400
        assert "Could not create schedule" in resp.json().get("detail", "")


class TestUpdateSchedule:
    @pytest.mark.asyncio
    async def test_update_found(self, client, admin_cookies, db):
        resp = _create_schedule(client, admin_cookies, {
            "name": "ChangeMe", "cron_expression": "0 9 * * *",
            "task_type": "testcase", "target_id": 1,
        })
        sid = resp.json()["id"]
        resp2 = client.put(f"/api/schedules/{sid}", json={
            "name": "Changed", "cron_expression": "0 10 * * *",
        }, cookies=admin_cookies)
        assert resp2.status_code == 200
        assert resp2.json()["name"] == "Changed"

    @pytest.mark.asyncio
    async def test_update_not_found(self, client, admin_cookies):
        resp = client.put("/api/schedules/99999", json={
            "name": "Nope", "cron_expression": "0 9 * * *",
        }, cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_update_invalid_cron(self, client, admin_cookies):
        resp = _create_schedule(client, admin_cookies, {
            "name": "BadCronUpdate", "cron_expression": "0 9 * * *",
            "task_type": "testcase", "target_id": 1,
        })
        sid = resp.json()["id"]
        resp2 = client.put(f"/api/schedules/{sid}", json={
            "cron_expression": "not-a-cron",
        }, cookies=admin_cookies)
        assert resp2.status_code == 400
        assert "Invalid cron" in resp2.json().get("detail", "")

    @pytest.mark.asyncio
    async def test_update_commit_failure(self, client, admin_cookies, db, monkeypatch):
        resp = _create_schedule(client, admin_cookies, {
            "name": "UpdateBoom", "cron_expression": "0 9 * * *",
            "task_type": "testcase", "target_id": 1,
        })
        sid = resp.json()["id"]
        monkeypatch.setattr(db, "commit", _fail_route_commit(db, "db down"))
        resp2 = client.put(f"/api/schedules/{sid}", json={
            "name": "ShouldFail",
        }, cookies=admin_cookies)
        assert resp2.status_code == 400
        assert "Could not update schedule" in resp2.json().get("detail", "")

    @pytest.mark.asyncio
    async def test_update_partial(self, client, admin_cookies):
        resp = _create_schedule(client, admin_cookies, {
            "name": "PartialOriginal", "cron_expression": "0 9 * * *",
            "task_type": "testcase", "target_id": 1,
        })
        sid = resp.json()["id"]
        original_cron = resp.json()["cron_expression"]
        original_target = resp.json()["target_id"]
        resp2 = client.put(f"/api/schedules/{sid}", json={
            "name": "PartialUpdated",
        }, cookies=admin_cookies)
        assert resp2.status_code == 200
        body = resp2.json()
        assert body["name"] == "PartialUpdated"
        assert body["cron_expression"] == original_cron
        assert body["target_id"] == original_target


class TestDeleteSchedule:
    @pytest.mark.asyncio
    async def test_delete_found(self, client, admin_cookies):
        resp = _create_schedule(client, admin_cookies, {
            "name": "DeleteMe", "cron_expression": "0 9 * * *",
            "task_type": "testcase", "target_id": 1,
        })
        sid = resp.json()["id"]
        resp2 = client.delete(f"/api/schedules/{sid}", cookies=admin_cookies)
        assert resp2.status_code == 200

    @pytest.mark.asyncio
    async def test_delete_not_found(self, client, admin_cookies):
        resp = client.delete("/api/schedules/99999", cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_delete_commit_failure(self, client, admin_cookies, db, monkeypatch):
        resp = _create_schedule(client, admin_cookies, {
            "name": "DeleteBoom", "cron_expression": "0 9 * * *",
            "task_type": "testcase", "target_id": 1,
        })
        sid = resp.json()["id"]
        monkeypatch.setattr(db, "commit", _fail_route_commit(db, "db down"))
        resp2 = client.delete(f"/api/schedules/{sid}", cookies=admin_cookies)
        assert resp2.status_code == 400
        assert "Could not delete schedule" in resp2.json().get("detail", "")


class TestToggleSchedule:
    @pytest.mark.asyncio
    async def test_toggle_found(self, client, admin_cookies):
        resp = _create_schedule(client, admin_cookies, {
            "name": "ToggleMe", "cron_expression": "0 9 * * *",
            "task_type": "testcase", "target_id": 1,
        })
        sid = resp.json()["id"]
        resp2 = client.put(f"/api/schedules/{sid}/toggle", cookies=admin_cookies)
        assert resp2.status_code == 200
        # Toggled off
        assert resp2.json()["enabled"] is False

    @pytest.mark.asyncio
    async def test_toggle_not_found(self, client, admin_cookies):
        resp = client.put("/api/schedules/99999/toggle", cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_toggle_re_enable_recomputes_next_run(self, client, admin_cookies):
        resp = _create_schedule(client, admin_cookies, {
            "name": "ReEnable", "cron_expression": "0 9 * * *",
            "task_type": "testcase", "target_id": 1,
        })
        sid = resp.json()["id"]
        off = client.put(f"/api/schedules/{sid}/toggle", cookies=admin_cookies)
        assert off.status_code == 200
        assert off.json()["enabled"] is False

        on = client.put(f"/api/schedules/{sid}/toggle", cookies=admin_cookies)
        assert on.status_code == 200
        body = on.json()
        assert body["enabled"] is True
        assert body["next_run_at"] is not None

    @pytest.mark.asyncio
    async def test_toggle_commit_failure(self, client, admin_cookies, db, monkeypatch):
        resp = _create_schedule(client, admin_cookies, {
            "name": "ToggleBoom", "cron_expression": "0 9 * * *",
            "task_type": "testcase", "target_id": 1,
        })
        sid = resp.json()["id"]
        monkeypatch.setattr(db, "commit", _fail_route_commit(db, "db down"))
        resp2 = client.put(f"/api/schedules/{sid}/toggle", cookies=admin_cookies)
        assert resp2.status_code == 400
        assert "Could not toggle schedule" in resp2.json().get("detail", "")


class TestAuth:
    @pytest.mark.asyncio
    async def test_unauthenticated(self, client):
        resp = client.get("/api/schedules/")
        assert resp.status_code == 401
