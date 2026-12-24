"""098 执行中心服务：计划、启动、停止、重跑、批次列表与资源状态。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.db_models  # noqa: F401
from app.config import get_settings
from app.database import Base
from app.db_models import (
    AuditLog,
    Environment,
    HarnessChange,
    Project,
    QueuedJob,
    RunBatch,
    TestCase,
    TestRun,
    User,
    WorkerHeartbeat,
)
from app.services import harness_execution
from app.tz import now as tz_now


def _api_spec() -> dict:
    return {
        "schema_version": 1,
        "steps": [
            {
                "name": "健康检查",
                "order": 1,
                "enable": True,
                "request": {
                    "method": "GET",
                    "url": "{{base_url}}/health",
                    "body": {"type": "none", "content": ""},
                },
                "assertions": [{"name": "状态码 200", "type": "status_code", "condition": "equals", "expected": "200"}],
            }
        ],
        "variables": [{"name": "base_url", "value": "http://127.0.0.1:8002"}],
    }


@pytest_asyncio.fixture
async def exec_env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        p1 = Project(name="执行项目一", base_url="http://127.0.0.1:8002")
        p2 = Project(name="执行项目二", base_url="http://127.0.0.1:8002")
        db.add_all([p1, p2])
        await db.flush()
        admin = User(username="exec-admin", password_hash="x", role="admin", status="active")
        member = User(
            username="exec-member", password_hash="x", role="tester", status="active", project_ids=[p1.id]
        )
        outsider = User(
            username="exec-outsider", password_hash="x", role="tester", status="active", project_ids=[p2.id]
        )
        db.add_all([admin, member, outsider])
        await db.flush()
        api_case = TestCase(
            project_id=p1.id,
            project_case_number=1,
            name="接口健康检查",
            case_kind="api",
            api_spec=_api_spec(),
        )
        api_case2 = TestCase(
            project_id=p1.id,
            project_case_number=2,
            name="接口状态检查",
            case_kind="api",
            api_spec=_api_spec(),
        )
        ui_case = TestCase(
            project_id=p1.id,
            project_case_number=3,
            name="UI 登录流程",
            case_kind="ui",
        )
        other_case = TestCase(
            project_id=p2.id,
            project_case_number=1,
            name="外部项目用例",
            case_kind="api",
            api_spec=_api_spec(),
        )
        db.add_all([api_case, api_case2, ui_case, other_case])
        await db.flush()
        env1 = Environment(
            project_id=p1.id, name="测试环境", base_url="http://127.0.0.1:8002", browser="chromium"
        )
        env2 = Environment(project_id=p2.id, name="外部环境", base_url="http://127.0.0.1:8002")
        db.add_all([env1, env2])
        await db.flush()
        batch_running = RunBatch(
            project_id=p1.id, name="运行中批次", status="running", total_cases=1, passed=0, failed=0
        )
        batch_failed = RunBatch(
            project_id=p1.id, name="失败批次", status="failed", total_cases=2, passed=1, failed=1
        )
        batch_p2 = RunBatch(project_id=p2.id, name="外部批次", status="running", total_cases=1)
        db.add_all([batch_running, batch_failed, batch_p2])
        await db.flush()
        run_ui = TestRun(
            case_id=ui_case.id,
            batch_id=batch_running.id,
            status="running",
            start_time=tz_now(),
            execution_mode="server",
        )
        run_failed = TestRun(
            case_id=api_case.id,
            batch_id=batch_failed.id,
            status="failed",
            failure_kind="assertion",
            failure_reason="断言失败",
            start_time=tz_now(),
            execution_mode="server",
        )
        db.add_all([run_ui, run_failed])
        # worker 心跳：1 live、1 stale、1 dead
        now = tz_now()
        db.add_all(
            [
                WorkerHeartbeat(
                    worker_id="w-live", hostname="host", pid=1, status="live", heartbeat_at=now
                ),
                WorkerHeartbeat(
                    worker_id="w-stale",
                    hostname="host",
                    pid=2,
                    status="live",
                    heartbeat_at=now - __import__("datetime").timedelta(minutes=5),
                ),
                WorkerHeartbeat(worker_id="w-dead", hostname="host", pid=3, status="dead", heartbeat_at=now),
                QueuedJob(kind="batch", payload={}, status="queued"),
                QueuedJob(kind="batch", payload={}, status="running"),
                QueuedJob(kind="batch", payload={}, status="done"),
            ]
        )
        await db.commit()
        ids = {
            "p1": p1.id,
            "p2": p2.id,
            "admin": admin.id,
            "member": member.id,
            "outsider": outsider.id,
            "api": api_case.id,
            "api2": api_case2.id,
            "ui": ui_case.id,
            "other": other_case.id,
            "env1": env1.id,
            "env2": env2.id,
            "batch_running": batch_running.id,
            "batch_failed": batch_failed.id,
            "batch_p2": batch_p2.id,
        }
    yield {"maker": maker, "ids": ids}
    await engine.dispose()


async def _get(db_maker, model, key):
    async with db_maker() as db:
        return await db.get(model, key)


@pytest.mark.asyncio
async def test_build_plan_normal_and_read_only(exec_env):
    ids = exec_env["ids"]
    async with exec_env["maker"]() as db:
        member = await db.get(User, ids["member"])
        before = (await db.execute(select(func.count()).select_from(RunBatch))).scalar_one()
        plan = await harness_execution.build_execution_plan(
            db, member, ids["p1"], case_ids=[ids["api"], ids["ui"]], environment_id=ids["env1"]
        )
        after = (await db.execute(select(func.count()).select_from(RunBatch))).scalar_one()
    assert plan["ok"] is True
    assert after == before
    assert plan["project_id"] == ids["p1"]
    assert plan["case_ids"] == [ids["api"], ids["ui"]]
    assert [c["name"] for c in plan["cases"]] == ["接口健康检查", "UI 登录流程"]
    assert plan["environment_name"] == "测试环境"
    assert plan["browser"] == "chromium"
    assert plan["concurrency"] == 1  # 混合批次固定串行
    assert plan["estimated_seconds"] > 0
    assert any("串行" in r for r in plan["risks"])
    assert plan["reasons"] == []
    assert plan["rationale"]


@pytest.mark.asyncio
async def test_build_plan_pure_api_concurrency_and_invalid(exec_env):
    ids = exec_env["ids"]
    async with exec_env["maker"]() as db:
        member = await db.get(User, ids["member"])
        plan = await harness_execution.build_execution_plan(
            db,
            member,
            ids["p1"],
            case_ids=[ids["api"], ids["api2"]],
            environment_id=ids["env1"],
            concurrency=3,
        )
        bad_conc = await harness_execution.build_execution_plan(
            db,
            member,
            ids["p1"],
            case_ids=[ids["api"], ids["api2"]],
            environment_id=ids["env1"],
            concurrency=33,
        )
        mixed_conc = await harness_execution.build_execution_plan(
            db,
            member,
            ids["p1"],
            case_ids=[ids["api"], ids["ui"]],
            environment_id=ids["env1"],
            concurrency=3,
        )
    assert plan["ok"] is True and plan["concurrency"] == 3
    assert any("并发" in r for r in plan["risks"])
    assert bad_conc["ok"] is False and any("concurrency" in r for r in bad_conc["reasons"])
    assert mixed_conc["ok"] is False and any("并发" in r for r in mixed_conc["reasons"])


@pytest.mark.asyncio
async def test_build_plan_missing_cases_or_env_returns_reasons(exec_env):
    ids = exec_env["ids"]
    async with exec_env["maker"]() as db:
        member = await db.get(User, ids["member"])
        no_cases = await harness_execution.build_execution_plan(
            db, member, ids["p1"], case_ids=[], environment_id=ids["env1"]
        )
        no_env = await harness_execution.build_execution_plan(
            db, member, ids["p1"], case_ids=[ids["api"]], environment_id=None
        )
        missing = await harness_execution.build_execution_plan(
            db,
            member,
            ids["p1"],
            case_ids=[99999, ids["other"]],
            environment_id=ids["env2"],
        )
    assert no_cases["ok"] is False and any("未选择用例" in r for r in no_cases["reasons"])
    assert no_env["ok"] is False and any("未选择环境" in r for r in no_env["reasons"])
    assert missing["ok"] is False
    joined = "；".join(missing["reasons"])
    assert "99999" in joined and "不属于项目" in joined


@pytest.mark.asyncio
async def test_project_permission_denied_returns_404(exec_env):
    ids = exec_env["ids"]
    async with exec_env["maker"]() as db:
        outsider = await db.get(User, ids["outsider"])
        with pytest.raises(HTTPException) as exc:
            await harness_execution.build_execution_plan(
                db, outsider, ids["p1"], case_ids=[ids["api"]], environment_id=ids["env1"]
            )
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc2:
            await harness_execution.start_execution(
                db, outsider, ids["p1"], {"case_ids": [ids["api"]], "environment_id": ids["env1"]}
            )
        assert exc2.value.status_code == 404


@pytest.mark.asyncio
async def test_start_execution_calls_batch_run_once_and_records(exec_env, monkeypatch):
    ids = exec_env["ids"]
    fake = AsyncMock(return_value={"batch_id": 501, "total": 2, "started": 2, "status": "running"})
    monkeypatch.setattr("app.routers.testcase.execution._server.batch_run_cases", fake)
    async with exec_env["maker"]() as db:
        member = await db.get(User, ids["member"])
        plan = await harness_execution.build_execution_plan(
            db,
            member,
            ids["p1"],
            case_ids=[ids["api"], ids["api2"]],
            environment_id=ids["env1"],
            concurrency=2,
        )
        result = await harness_execution.start_execution(db, member, ids["p1"], plan, session_id="sess-exec")
    assert fake.await_count == 1
    req = fake.await_args.args[0]
    assert req.case_ids == [ids["api"], ids["api2"]]
    assert req.environment_id == ids["env1"]
    assert req.concurrency == 2
    assert req.source == "harness"
    assert result["ok"] is True and result["batch_id"] == 501
    assert result["data"]["case_count"] == 2
    async with exec_env["maker"]() as db:
        changes = (await db.execute(select(HarnessChange))).scalars().all()
        assert len(changes) == 1 and changes[0].action == "start" and changes[0].entity_type == "batch"
        assert changes[0].entity_id == "501"
        audits = (await db.execute(select(AuditLog).where(AuditLog.action == "harness.start"))).scalars().all()
        assert len(audits) == 1


@pytest.mark.asyncio
async def test_start_execution_invalid_plan_does_not_call_runner(exec_env, monkeypatch):
    ids = exec_env["ids"]
    fake = AsyncMock()
    monkeypatch.setattr("app.routers.testcase.execution._server.batch_run_cases", fake)
    async with exec_env["maker"]() as db:
        member = await db.get(User, ids["member"])
        with pytest.raises(HTTPException) as exc:
            await harness_execution.start_execution(
                db, member, ids["p1"], {"case_ids": [ids["api"]], "environment_id": None}
            )
    assert exc.value.status_code == 400
    assert fake.await_count == 0


@pytest.mark.asyncio
async def test_stop_execution_validates_and_cancels(exec_env):
    ids = exec_env["ids"]
    async with exec_env["maker"]() as db:
        member = await db.get(User, ids["member"])
        with pytest.raises(HTTPException) as forbidden:
            await harness_execution.stop_execution(db, member, ids["batch_p2"])
        assert forbidden.value.status_code == 404
        result = await harness_execution.stop_execution(db, member, ids["batch_running"], session_id="sess-stop")
        with pytest.raises(HTTPException) as again:
            await harness_execution.stop_execution(db, member, ids["batch_running"])
        assert again.value.status_code == 409
    assert result["ok"] is True and result["batch_id"] == ids["batch_running"]
    assert result["status"] == "cancelled"
    async with exec_env["maker"]() as db:
        batch = await db.get(RunBatch, ids["batch_running"])
        assert batch.status == "cancelled" and batch.finished_at is not None
        run = (await db.execute(select(TestRun).where(TestRun.batch_id == ids["batch_running"]))).scalars().first()
        assert run.status == "cancelled"
        change = (await db.execute(select(HarnessChange).where(HarnessChange.action == "stop"))).scalars().first()
        assert change is not None and change.before == {"status": "running"}


@pytest.mark.asyncio
async def test_retry_failed_execution_delegates_to_rerun(exec_env, monkeypatch):
    ids = exec_env["ids"]
    fake_batch = SimpleNamespace(id=600, project_id=ids["p1"], name="失败批次 · 仅失败重跑")
    fake = AsyncMock(
        return_value={"batch": fake_batch, "total": 1, "case_ids": [ids["api"]], "truncated": 0}
    )
    monkeypatch.setattr("app.services.batch_rerun.create_rerun_batch", fake)
    async with exec_env["maker"]() as db:
        member = await db.get(User, ids["member"])
        result = await harness_execution.retry_failed_execution(db, member, ids["batch_failed"], session_id="sess-retry")
        with pytest.raises(HTTPException) as forbidden:
            await harness_execution.retry_failed_execution(db, member, ids["batch_p2"])
        assert forbidden.value.status_code == 404
    assert fake.await_count == 1
    assert fake.await_args.args[1].id == ids["batch_failed"]
    assert result["ok"] is True
    assert result["parent_batch_id"] == ids["batch_failed"] and result["batch_id"] == 600
    async with exec_env["maker"]() as db:
        change = (await db.execute(select(HarnessChange).where(HarnessChange.action == "retry"))).scalars().first()
        assert change is not None and change.entity_id == "600"
        assert change.after["parent_batch_id"] == ids["batch_failed"]


@pytest.mark.asyncio
async def test_list_batches_filters_by_project_permission(exec_env):
    ids = exec_env["ids"]
    async with exec_env["maker"]() as db:
        member = await db.get(User, ids["member"])
        admin = await db.get(User, ids["admin"])
        mine = await harness_execution.list_batches(db, member)
        filtered = await harness_execution.list_batches(db, member, project_id=ids["p1"], status="failed")
        all_batches = await harness_execution.list_batches(db, admin)
        with pytest.raises(HTTPException) as exc:
            await harness_execution.list_batches(db, member, project_id=ids["p2"])
        assert exc.value.status_code == 404
    assert mine["data"]["total"] == 2
    assert all(item["project_id"] == ids["p1"] for item in mine["data"]["items"])
    assert filtered["data"]["total"] == 1 and filtered["data"]["items"][0]["id"] == ids["batch_failed"]
    assert all_batches["data"]["total"] == 3


@pytest.mark.asyncio
async def test_resource_status_reads_real_tables(exec_env, monkeypatch):
    ids = exec_env["ids"]
    from types import SimpleNamespace

    from core.browser_pool import BrowserPool
    from agent import manager as agent_manager_mod

    async def fake_agents():
        return [SimpleNamespace(name="client-1"), SimpleNamespace(name="client-2")]

    monkeypatch.setattr(agent_manager_mod.agent_manager, "get_online_agents", fake_agents)
    monkeypatch.setattr(BrowserPool, "_instances", {"local": object()}, raising=False)
    async with exec_env["maker"]() as db:
        member = await db.get(User, ids["member"])
        res = await harness_execution.resource_status(db, member, project_id=ids["p1"])
        with pytest.raises(HTTPException) as exc:
            await harness_execution.resource_status(db, member, project_id=ids["p2"])
        assert exc.value.status_code == 404
    data = res["data"]
    assert data["workers_total"] == 3
    assert data["workers_online"] >= 1
    assert data["browsers_total"] == 3  # 本地池 1 + 在线客户端 2
    assert data["browsers_busy"] == 1
    assert data["queue_running"] == 1 and data["queue_queued"] == 1
    assert data["stale_after_s"] >= 1
