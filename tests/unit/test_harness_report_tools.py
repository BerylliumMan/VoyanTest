"""098 报告域原生工具：读工具、LLM 分析、写工具预演/审批与权限。"""

from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.database  # noqa: F401
import app.db_models  # noqa: F401
from app.database import Base
from app.db_models import (
    ApiAiAnalysis,
    HarnessChange,
    HarnessInsight,
    Project,
    RunBatch,
    TestCase,
    TestRun,
    User,
)
from app.services.harness_insights import ANALYSIS_KIND
from app.services.llm_json import LLMUnavailable
from core.agent_harness.policy import evaluate_policy
from core.agent_harness.tool_risks import risk_of
from core.agent_harness.tools import ToolBus


@pytest_asyncio.fixture
async def report_tool_env(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(app.database, "AsyncSessionLocal", maker)
    async with maker() as db:
        p1 = Project(name="报告工具项目一", base_url="http://127.0.0.1:8002")
        p2 = Project(name="报告工具项目二", base_url="http://127.0.0.1:8002")
        db.add_all([p1, p2])
        await db.flush()
        admin = User(username="report-tool-admin", password_hash="x", role="admin", status="active")
        member = User(
            username="report-tool-member", password_hash="x", role="tester", status="active", project_ids=[p1.id]
        )
        db.add_all([admin, member])
        await db.flush()
        case_ui = TestCase(project_id=p1.id, project_case_number=1, name="结算页提交", case_kind="ui")
        case_api = TestCase(project_id=p1.id, project_case_number=2, name="健康检查", case_kind="api")
        db.add_all([case_ui, case_api])
        await db.flush()
        failed = RunBatch(
            project_id=p1.id,
            name="报告工具失败批次",
            status="failed",
            total_cases=2,
            passed=0,
            failed=2,
            failure_summary={"assertion": 1, "env": 1},
        )
        other = RunBatch(project_id=p2.id, name="外部失败批次", status="failed", total_cases=1, passed=0, failed=1)
        db.add_all([failed, other])
        await db.flush()
        run_ui = TestRun(
            case_id=case_ui.id,
            batch_id=failed.id,
            status="failed",
            failure_kind="assertion",
            failure_reason="断言失败: 期望包含 提交成功，实际为 提交失败",
            duration=800,
        )
        run_api = TestRun(
            case_id=case_api.id,
            batch_id=failed.id,
            status="failed",
            failure_kind="env",
            failure_reason="连接失败 (ConnectError)",
            duration=200,
        )
        db.add_all([run_ui, run_api])
        await db.commit()
        ids = {
            "p1": p1.id,
            "p2": p2.id,
            "admin": admin.id,
            "member": member.id,
            "failed": failed.id,
            "other": other.id,
            "run_ui": run_ui.id,
            "run_api": run_api.id,
        }
    yield {"maker": maker, "ids": ids}
    await engine.dispose()


def _bus(env, *, user="admin", project="p1"):
    ids = env["ids"]
    return ToolBus(
        None,
        session_id="sess-report-tools",
        project_id=ids[project] if project else None,
        user_id=ids[user],
    )


async def _count(maker, model):
    async with maker() as db:
        return (await db.execute(select(func.count()).select_from(model))).scalar_one()


@pytest.mark.asyncio
async def test_report_read_tools_and_llm_analysis(report_tool_env, monkeypatch):
    ids = report_tool_env["ids"]
    assert risk_of("platform_list_reports") == "read"
    assert risk_of("platform_report_detail") == "read"
    assert risk_of("platform_report_analyze") == "read"
    assert risk_of("platform_report_to_case") == "write"
    assert risk_of("platform_report_to_defect") == "write"
    assert risk_of("platform_share_report") == "write"
    profile = {"tool_allowlist": ["platform_report_to_case", "platform_list_reports"], "approval_tools": []}
    assert evaluate_policy(profile, "platform_report_to_case") == "approval"
    assert evaluate_policy(profile, "platform_list_reports") == "allow"

    bus = _bus(report_tool_env)
    listed = await bus.execute("platform_list_reports", {"project_id": ids["p1"]})
    assert listed["ok"] is True, listed
    assert listed["data"]["total"] == 1
    assert listed["data"]["items"][0]["id"] == ids["failed"]
    assert set(listed["data"]["items"][0]["failure_kinds"]) == {"env", "assertion"}
    assert "最近 1 个批次" in listed["summary"]

    detail = await bus.execute("platform_report_detail", {"batch_id": ids["failed"]})
    assert detail["ok"] is True, detail
    assert detail["data"]["failed_runs"] and detail["data"]["failed_runs"][0]["run_id"] == ids["run_ui"]
    assert detail["data"]["analysis"]["source"] == "rule"

    # 跨项目访问被拒绝
    member_bus = _bus(report_tool_env, user="member")
    denied = await member_bus.execute("platform_report_detail", {"batch_id": ids["other"]})
    assert denied["ok"] is False
    denied_list = await member_bus.execute("platform_list_reports", {"project_id": ids["p2"]})
    assert denied_list["ok"] is False

    no_user = ToolBus(None, session_id="sess-no-user", project_id=ids["p1"], user_id=None)
    assert (await no_user.execute("platform_list_reports", {}))["ok"] is False

    calls: list[dict] = []

    async def fake_call_json(system, payload, **kwargs):
        calls.append(payload)
        return {
            "verdict": "断言期望与页面实际文案不一致。",
            "failures": [
                {"run_id": ids["run_ui"], "root_cause": "按钮提交后文案未切换", "suggestion": "确认提交接口与前端状态"},
                {"run_id": 999999, "root_cause": "虚构", "suggestion": "删除"},
            ],
            "actions": [{"label": "转为回归用例", "tool": "platform_report_to_case", "reason": "沉淀"}],
        }

    monkeypatch.setattr("app.services.harness_insights.call_json", fake_call_json)
    analyzed = await bus.execute("platform_report_analyze", {"batch_id": ids["failed"]})
    assert analyzed["ok"] is True, analyzed
    assert analyzed["data"]["source"] == "llm"
    assert analyzed["data"]["verdict"].startswith("断言期望")
    assert [f["run_id"] for f in analyzed["data"]["failures"]] == [ids["run_ui"]]
    assert analyzed["data"]["failures"][0]["evidence_ids"] == [f"run:{ids['run_ui']}"]
    assert len(calls) == 1
    assert "来源 llm" in analyzed["summary"]

    cached = await bus.execute("platform_report_analyze", {"batch_id": ids["failed"]})
    assert cached["ok"] is True
    assert cached["data"]["source"] == "llm"
    assert len(calls) == 1, "新鲜缓存不得重复调用模型"

    # 清掉缓存且模型不可用 → 规则回落
    async with report_tool_env["maker"]() as db:
        await db.execute(delete(HarnessInsight).where(HarnessInsight.kind == ANALYSIS_KIND))
        await db.commit()

    async def unavailable(*args, **kwargs):
        raise LLMUnavailable("no model")

    monkeypatch.setattr("app.services.harness_insights.call_json", unavailable)
    fallback = await bus.execute("platform_report_analyze", {"batch_id": ids["failed"]})
    assert fallback["ok"] is True, fallback
    assert fallback["data"]["source"] == "rule"
    assert fallback["data"]["failures"]


@pytest.mark.asyncio
async def test_report_to_case_preview_and_apply(report_tool_env):
    ids = report_tool_env["ids"]
    bus = _bus(report_tool_env)
    before_cases = await _count(report_tool_env["maker"], TestCase)
    before_changes = await _count(report_tool_env["maker"], HarnessChange)
    args = {"batch_id": ids["failed"], "run_id": ids["run_ui"], "name": "结算页回归用例"}

    preview = await bus.prepare_write("platform_report_to_case", args)
    assert preview["ok"] is True, preview
    data = preview["data"]
    assert data["preview"]["run_id"] == ids["run_ui"]
    assert data["preview"]["case_name"] == "结算页回归用例"
    assert data["preview"]["case_kind"] == "ui"
    assert data["preview"]["description"].startswith("来源：批次 #")
    assert data["changes"][0]["entity_type"] == "case"
    assert await _count(report_tool_env["maker"], TestCase) == before_cases, "预演不得写库"
    assert await _count(report_tool_env["maker"], HarnessChange) == before_changes

    approval = await bus.approval_preview("platform_report_to_case", args)
    assert approval["ok"] is True, approval
    assert approval["risk"] == "write"
    assert approval["preview"]["tool"] == "platform_report_to_case"
    assert approval["preview"]["changes"][0]["entity_type"] == "case"

    applied = await bus.execute_approved("platform_report_to_case", args)
    assert applied["ok"] is True, applied
    result = applied["data"]
    assert result["case_kind"] == "ui"
    assert result["from_batch_id"] == ids["failed"]
    assert result["from_run_id"] == ids["run_ui"]
    assert await _count(report_tool_env["maker"], TestCase) == before_cases + 1
    assert await _count(report_tool_env["maker"], HarnessChange) == before_changes + 1
    async with report_tool_env["maker"]() as db:
        case = await db.get(TestCase, result["case_id"])
        assert case is not None
        assert case.name == "结算页回归用例"
        assert case.case_kind == "ui"
        assert "断言失败" in (case.description or "")
        assert "report:" in (case.tags or "")

    missing = await bus.execute_approved("platform_report_to_case", {"batch_id": 999999})
    assert missing["ok"] is False
    assert missing["data"]["status_code"] == 404


@pytest.mark.asyncio
async def test_report_to_defect_and_share_preview_and_apply(report_tool_env, monkeypatch):
    ids = report_tool_env["ids"]
    bus = _bus(report_tool_env)
    before_changes = await _count(report_tool_env["maker"], HarnessChange)

    # 分享：预演不写 token，执行后才生成且幂等
    preview = await bus.prepare_write("platform_share_report", {"batch_id": ids["failed"]})
    assert preview["ok"] is True, preview
    assert preview["data"]["preview"]["batch_id"] == ids["failed"]
    assert preview["data"]["preview"]["already_shared"] is False
    assert preview["data"]["changes"][0]["action"] == "share"
    async with report_tool_env["maker"]() as db:
        batch = await db.get(RunBatch, ids["failed"])
        assert batch.share_token is None, "预演不得写入分享 token"

    shared = await bus.execute_approved("platform_share_report", {"batch_id": ids["failed"]})
    assert shared["ok"] is True, shared
    shared_data = shared["data"]
    token = shared_data["token"]
    assert token and len(token) == 24
    assert shared_data["url"] == f"/api/harness/share/{token}"
    assert shared_data["pdf_url"] == f"/api/harness/share/{token}/pdf"
    assert "只读分享链接" in shared["summary"]

    shared_again = await bus.execute_approved("platform_share_report", {"batch_id": ids["failed"]})
    assert shared_again["ok"] is True
    assert shared_again["data"]["token"] == token

    # 缺陷报告：预演 → 审批执行（force 重新生成）
    before_defects = await _count(report_tool_env["maker"], ApiAiAnalysis)
    dpreview = await bus.prepare_write("platform_report_to_defect", {"batch_id": ids["failed"], "run_id": ids["run_ui"]})
    assert dpreview["ok"] is True, dpreview
    assert dpreview["data"]["changes"][0]["entity_type"] == "quality_defect"
    assert "[" in dpreview["data"]["preview"]["title"]
    assert await _count(report_tool_env["maker"], ApiAiAnalysis) == before_defects

    dapplied = await bus.execute_approved("platform_report_to_defect", {"batch_id": ids["failed"], "run_id": ids["run_ui"]})
    assert dapplied["ok"] is True, dapplied
    defect = dapplied["data"]
    assert defect["analysis_id"]
    assert defect["run_id"] == ids["run_ui"]
    assert "markdown" in defect and defect["markdown"]
    assert defect["evidence_url"].endswith("/evidence.zip")
    assert await _count(report_tool_env["maker"], ApiAiAnalysis) == before_defects + 1

    # 分享 + 缺陷两次写动作各记一条 change（case 测试另计）
    assert await _count(report_tool_env["maker"], HarnessChange) >= before_changes + 3

    # 无 failed run 的批次：预演返回 404 语义
    async with report_tool_env["maker"]() as db:
        passed = RunBatch(project_id=ids["p1"], name="通过批次", status="passed", total_cases=1, passed=1, failed=0)
        db.add(passed)
        await db.commit()
        passed_id = passed.id
    none_failed = await bus.execute_approved("platform_report_to_case", {"batch_id": passed_id})
    assert none_failed["ok"] is False
    assert none_failed["data"]["status_code"] == 400
    assert "没有失败用例" in none_failed["summary"]
