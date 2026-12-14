# tests/contract/test_run_debug.py
"""run-debug 端点契约测试 —— POST /api/testcases/{case_id}/run-debug"""
import pytest
from sqlalchemy import select
from app import db_models


class TestRunDebug:
    """POST /api/testcases/{case_id}/run-debug — 启动调试运行"""

    @pytest.fixture(autouse=True)
    def _mock_debug_mode(self, monkeypatch):
        """所有用例统一 mock _run_debug_mode，避免真实 Playwright 执行。"""
        from app.routers.testcase import execution as exec_module

        async def _fake_debug(case_id, batch_id, run_id, environment_id=None):
            return None

        monkeypatch.setattr(exec_module, "_run_debug_mode", _fake_debug)

    # ── 正向路径 ──────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_run_debug_success(self, client, admin_cookies, sample_testcase):
        """管理员启动调试运行 → 200，响应包含 batch_id / run_id / case_id / status"""
        cid = sample_testcase["id"]
        resp = client.post(f"/api/testcases/{cid}/run-debug", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["batch_id"] > 0
        assert data["run_id"] > 0
        assert data["case_id"] == cid
        assert data["status"] == "debug_running"

    @pytest.mark.asyncio
    async def test_run_debug_returns_batch_and_run_as_integers(self, client, admin_cookies, sample_testcase):
        """验证 batch_id 和 run_id 为整数类型"""
        cid = sample_testcase["id"]
        resp = client.post(f"/api/testcases/{cid}/run-debug", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data["batch_id"], int)
        assert isinstance(data["run_id"], int)
        assert data["batch_id"] > 0
        assert data["run_id"] > 0

    @pytest.mark.asyncio
    async def test_run_debug_creates_db_records(self, client, admin_cookies, sample_testcase, db):
        """API 调用后验证 DB 中存在 batch 和 run 记录且状态正确"""
        cid = sample_testcase["id"]
        resp = client.post(f"/api/testcases/{cid}/run-debug", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()

        # 验证 batch 记录
        batch_result = await db.execute(
            select(db_models.RunBatch).where(db_models.RunBatch.id == data["batch_id"])
        )
        batch = batch_result.scalar_one_or_none()
        assert batch is not None
        assert batch.status == "running"
        assert batch.total_cases == 1

        # 验证 run 记录（batch_id 由 create_test_run 未传入，故为 None）
        run_result = await db.execute(
            select(db_models.TestRun).where(db_models.TestRun.id == data["run_id"])
        )
        run = run_result.scalar_one_or_none()
        assert run is not None
        assert run.case_id == cid
        assert run.status == "running"

    @pytest.mark.asyncio
    async def test_run_debug_response_message_format(self, client, admin_cookies, sample_testcase):
        """验证响应 message 字段包含 WebSocket 日志路径"""
        cid = sample_testcase["id"]
        resp = client.post(f"/api/testcases/{cid}/run-debug", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert "message" in data
        assert "ws/logs" in data["message"] or "WebSocket" in data["message"]

    # ── 错误路径 ──────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_run_debug_case_not_found(self, client, admin_cookies):
        """不存在的 case_id → 404"""
        resp = client.post("/api/testcases/99999/run-debug", cookies=admin_cookies)
        assert resp.status_code == 404
        assert "not found" in resp.json()["detail"].lower()

    @pytest.mark.asyncio
    async def test_run_debug_unauthenticated(self, client, sample_testcase):
        """未认证访问 → 401 或 307"""
        client.cookies.clear()
        resp = client.post(f"/api/testcases/{sample_testcase['id']}/run-debug")
        assert resp.status_code in (401, 307)

    # ── 权限路径 ──────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_run_debug_tester_can_access(
        self, client, tester_cookies, sample_testcase, sample_project, tester_user, db
    ):
        """测试员可以访问 run-debug（非管理员专用端点）→ 200"""
        # tester 默认无项目授权，用例对其不可见（404）；这里显式授权当前项目
        tester_user.project_ids = [sample_project["id"]]
        await db.commit()
        cid = sample_testcase["id"]
        resp = client.post(f"/api/testcases/{cid}/run-debug", cookies=tester_cookies)
        assert resp.status_code == 200
        assert resp.json()["status"] == "debug_running"

    # ── 参数路径 ──────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_run_debug_with_environment(self, client, admin_cookies, sample_testcase, sample_project):
        """带 environment_id 参数启动调试运行 → 200"""
        # 创建环境
        env_resp = client.post(
            f"/api/projects/{sample_project['id']}/environments",
            json={
                "name": "调试环境",
                "base_url": "https://debug.example.com",
                "browser": "chromium",
                "headless": True,
            },
            cookies=admin_cookies,
        )
        assert env_resp.status_code == 200, env_resp.text
        env_id = env_resp.json()["id"]

        cid = sample_testcase["id"]
        resp = client.post(
            f"/api/testcases/{cid}/run-debug",
            json={"environment_id": env_id},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "debug_running"

    @pytest.mark.asyncio
    async def test_run_debug_without_body_works(self, client, admin_cookies, sample_testcase):
        """不发送请求体也应成功（environment_id 可选）→ 200"""
        cid = sample_testcase["id"]
        # 直接 POST 不传 json 参数
        resp = client.post(f"/api/testcases/{cid}/run-debug", cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["status"] == "debug_running"
