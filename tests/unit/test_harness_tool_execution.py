"""098 执行中心原生工具：读工具、写工具预演/审批、审批后启动/停止/重跑。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.database  # noqa: F401
import app.db_models  # noqa: F401
from app.database import Base
from app.db_models import (
    AuditLog,
    Environment,
    HarnessChange,
    Project,
    RunBatch,
    TestCase,
    TestRun,
    User,
)
from core.agent_harness.policy import evaluate_policy
from core.agent_harness.tool_risks import risk_of
from core.agent_harness.tools import ToolBus


def _api_spec() -> dict:
    return {
        "schema_version": 1,
        "steps": [
            {
                "name": "健康检查",
                "order": 1,
                "enable": True,
                "request": {"method": "GET", "url": "{{base_url}}/health", "body": {"type": "none", "content": ""}},
                "assertions": [{"name": "状态码 200", "type": "status_code", "condition": "equals", "expected": "200"}],
            }
        ],
        "variables": [{"name": "base_url", "value": "http://127.0.0.1:8002"}],
    }


@pytest_asyncio.fixture
async def tool_env(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(app.database, "AsyncSessionLocal", maker)
    async with maker() as db:
        p1 = Project(name="工具执行项目一", base_url="http://127.0.0.1:8002")
        p2 = Project(name="工具执行项目二", base_url="http://127.0.0.1:8002")
        db.add_all([p1, p2])
        await db.flush()
        admin = User(username="exec-tool-admin", password_hash="x", role="admin", status="active")
        member = User(
            username="exec-tool-member", password_hash="x", role="tester", status="active", project_ids=[p1.id]
        )
        db.add_all([admin, member])
        await db.flush()
        api1 = TestCase(project_id=p1.id, project_case_number=1, name="接口一", case_kind="api", api_spec=_api_spec())
        api2 = TestCase(project_id=p1.id, project_case_number=2, name="接口二", case_kind="api", api_spec=_api_spec())
        ui1 = TestCase(project_id=p1.id, project_case_number=3, name="UI 一", case_kind="ui")
        p2_case = TestCase(project_id=p2.id, project_case_number=1, name="外部用例", case_kind="api", api_spec=_api_spec())
        db.add_all([api1, api2, ui1, p2_case])
        await db.flush()
        env1 = Environment(project_id=p1.id, name="工具环境", base_url="http://127.0.0.1:8002")
        env2 = Environment(project_id=p2.id, name="外部环境", base_url="http://127.0.0.1:8002")
        db.add_all([env1, env2])
        await db.flush()
        running = RunBatch(project_id=p1.id, name="运行批次", status="running", total_cases=1)
        failed = RunBatch(project_id=p1.id, name="失败批次", status="failed", total_cases=1, passed=0, failed=1)
        empty_failed = RunBatch(project_id=p1.id, name="无失败批次", status="passed", total_cases=1, passed=1, failed=0)
        p2_batch = RunBatch(project_id=p2.id, name="外部批次", status="running", total_cases=1)
        db.add_all([running, failed, empty_failed, p2_batch])
        await db.flush()
        db.add_all(
            [
                TestRun(case_id=ui1.id, batch_id=running.id, status="running", execution_mode="server"),
                TestRun(case_id=api1.id, batch_id=failed.id, status="failed", failure_kind="assertion", execution_mode="server"),
                TestRun(case_id=api1.id, batch_id=empty_failed.id, status="passed", execution_mode="server"),
            ]
        )
        await db.commit()
        ids = {
            "p1": p1.id,
            "p2": p2.id,
            "admin": admin.id,
            "member": member.id,
            "api1": api1.id,
            "api2": api2.id,
            "ui1": ui1.id,
            "env1": env1.id,
            "env2": env2.id,
            "running": running.id,
            "failed": failed.id,
            "empty_failed": empty_failed.id,
            "p2_batch": p2_batch.id,
        }
    yield {"maker": maker, "ids": ids}
    await engine.dispose()


def _bus(tool_env, *, user_key="admin", project_key="p1"):
    ids = tool_env["ids"]
    return ToolBus(
        None,
        session_id="sess-tool-exec",
        project_id=ids.get(project_key) if project_key else None,
        user_id=ids.get(user_key),
    )


async def _count(maker, model):
    async with maker() as db:
        return (await db.execute(select(func.count()).select_from(model))).scalar_one()


@pytest.mark.asyncio
async def test_execution_policy_risk_requires_approval(tool_env):
    assert risk_of("platform_execution_start") == "write"
    assert risk_of("platform_execution_stop") == "destructive"
    profile = {"tool_allowlist": ["platform_execution_start", "platform_execution_stop"], "approval_tools": []}
    assert evaluate_policy(profile, "platform_execution_start") == "approval"
    assert evaluate_policy(profile, "platform_execution_stop") == "approval"
    assert evaluate_policy({"tool_allowlist": ["platform_execution_plan"]}, "platform_execution_plan") == "allow"
    assert evaluate_policy({"tool_allowlist": ["platform_execution_plan"]}, "platform_execution_start") == "deny"


@pytest.mark.asyncio
async def test_plan_and_resource_tools_are_read_only(tool_env):
    ids = tool_env["ids"]
    bus = _bus(tool_env)
    before = await _count(tool_env["maker"], RunBatch)
    plan = await bus.execute(
        "platform_execution_plan",
        {"case_ids": [ids["api1"], ids["api2"]], "environment_id": ids["env1"], "concurrency": 2},
    )
    assert plan["ok"] is True, plan
    data = plan["data"]
    assert data["environment_name"] == "工具环境"
    assert data["concurrency"] == 2
    assert [c["name"] for c in data["cases"]] == ["接口一", "接口二"]
    assert "risks" in data and "estimated_seconds" in data
    assert await _count(tool_env["maker"], RunBatch) == before

    batches = await bus.execute("platform_list_batches", {"project_id": ids["p1"]})
    assert batches["ok"] is True
    assert batches["data"]["total"] == 3
    assert {b["id"] for b in batches["data"]["items"]} == {ids["running"], ids["failed"], ids["empty_failed"]}

    resources = await bus.execute("platform_resource_status", {"project_id": ids["p1"]})
    assert resources["ok"] is True
    assert {"workers_online", "workers_total", "browsers_busy", "browsers_total", "queue_running", "queue_queued", "stale_after_s"} <= set(resources["data"])


@pytest.mark.asyncio
async def test_prepare_execution_start_previews_without_creating_batch(tool_env, monkeypatch):
    ids = tool_env["ids"]
    bus = _bus(tool_env)
    fake = AsyncMock(return_value={"batch_id": 777, "total": 2, "started": 2, "status": "running"})
    monkeypatch.setattr("app.routers.testcase.execution._server.batch_run_cases", fake)
    args = {"case_ids": [ids["api1"], ids["api2"]], "environment_id": ids["env1"], "concurrency": 2}
    before = await _count(tool_env["maker"], RunBatch)

    prepared = await bus.prepare_write("platform_execution_start", args)
    assert prepared["ok"] is True, prepared
    assert prepared.get("preview_only") is not True
    preview = prepared["data"]["preview"]
    assert preview["case_count"] == 2
    assert [c["id"] for c in preview["cases"]] == [ids["api1"], ids["api2"]]
    assert preview["environment_name"] == "工具环境"
    assert preview["concurrency"] == 2
    assert preview["risks"]
    assert await _count(tool_env["maker"], RunBatch) == before
    assert fake.await_count == 0

    approval = await bus.approval_preview("platform_execution_start", args)
    assert approval["ok"] is True
    assert approval["risk"] == "write"
    assert approval["preview"]["tool"] == "platform_execution_start"
    assert approval["preview"]["case_count"] == 2
    assert approval["preview"]["environment_name"] == "工具环境"
    assert approval["preview"]["concurrency"] == 2
    assert approval["preview"]["risks"]
    assert await _count(tool_env["maker"], RunBatch) == before
    assert fake.await_count == 0

    applied = await bus.apply_write("platform_execution_start", args)
    assert applied["ok"] is True and applied["batch_id"] == 777
    assert fake.await_count == 1
    req = fake.await_args.args[0]
    assert req.case_ids == [ids["api1"], ids["api2"]]
    assert req.concurrency == 2 and req.environment_id == ids["env1"] and req.source == "harness"
    async with tool_env["maker"]() as db:
        changes = (await db.execute(select(HarnessChange).where(HarnessChange.action == "start"))).scalars().all()
        assert len(changes) == 1 and changes[0].entity_id == "777"
        audits = (await db.execute(select(AuditLog).where(AuditLog.action == "harness.start"))).scalars().all()
        assert len(audits) == 1


@pytest.mark.asyncio
async def test_execution_start_denied_for_cross_project_case(tool_env, monkeypatch):
    ids = tool_env["ids"]
    bus = _bus(tool_env, user_key="member", project_key="p1")
    fake = AsyncMock()
    monkeypatch.setattr("app.routers.testcase.execution._server.batch_run_cases", fake)
    # 成员访问 p2 项目直接 404
    other = await bus.prepare_write("platform_execution_start", {"case_ids": [ids["api1"]], "environment_id": ids["env2"], "project_id": ids["p2"]})
    assert other["ok"] is False and other["data"]["status_code"] == 404
    # p1 计划里混入 p2 用例 → 计划校验失败，不启动
    mixed = await bus.prepare_write("platform_execution_start", {"case_ids": [ids["api1"], 99999], "environment_id": ids["env1"]})
    assert mixed["ok"] is False
    assert fake.await_count == 0


@pytest.mark.asyncio
async def test_stop_tool_previews_then_applies(tool_env):
    ids = tool_env["ids"]
    bus = _bus(tool_env)
    args = {"batch_id": ids["running"]}
    prepared = await bus.prepare_write("platform_execution_stop", args)
    assert prepared["ok"] is True
    assert prepared["data"]["before"]["status"] == "running"
    async with tool_env["maker"]() as db:
        batch = await db.get(RunBatch, ids["running"])
        assert batch.status == "running"
    approval = await bus.approval_preview("platform_execution_stop", args)
    assert approval["risk"] == "destructive"
    assert approval["before"]["status"] == "running"

    applied = await bus.apply_write("platform_execution_stop", args)
    assert applied["ok"] is True and applied["status"] == "cancelled"
    async with tool_env["maker"]() as db:
        batch = await db.get(RunBatch, ids["running"])
        assert batch.status == "cancelled" and batch.finished_at is not None
        change = (await db.execute(select(HarnessChange).where(HarnessChange.action == "stop"))).scalars().first()
        assert change is not None and change.entity_id == str(ids["running"])

    member_bus = _bus(tool_env, user_key="member", project_key="p1")
    denied = await member_bus.prepare_write("platform_execution_stop", {"batch_id": ids["p2_batch"]})
    assert denied["ok"] is False and denied["data"]["status_code"] == 404


@pytest.mark.asyncio
async def test_retry_tool_previews_then_applies(tool_env, monkeypatch):
    ids = tool_env["ids"]
    bus = _bus(tool_env)
    fake_batch = SimpleNamespace(id=900, project_id=ids["p1"], name="失败批次 · 仅失败重跑")
    fake = AsyncMock(return_value={"batch": fake_batch, "total": 1, "case_ids": [ids["api1"]], "truncated": 0})
    monkeypatch.setattr("app.services.batch_rerun.create_rerun_batch", fake)

    prepared = await bus.prepare_write("platform_retry_failed", {"batch_id": ids["failed"]})
    assert prepared["ok"] is True
    assert prepared["data"]["action"] == "retry"
    assert prepared["data"]["changes"][0]["case_count"] == 1
    assert fake.await_count == 0

    empty = await bus.prepare_write("platform_retry_failed", {"batch_id": ids["empty_failed"]})
    assert empty["ok"] is False and "没有可重跑" in empty["summary"]

    applied = await bus.apply_write("platform_retry_failed", {"batch_id": ids["failed"]})
    assert applied["ok"] is True
    assert applied["parent_batch_id"] == ids["failed"] and applied["batch_id"] == 900
    assert fake.await_count == 1
    async with tool_env["maker"]() as db:
        change = (await db.execute(select(HarnessChange).where(HarnessChange.action == "retry"))).scalars().first()
        assert change is not None and change.entity_id == "900"
