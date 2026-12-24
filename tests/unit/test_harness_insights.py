"""098 报告洞察：页面摘要缓存、批次失败分析（LLM/规则回落）、报告列表/详情。"""

from __future__ import annotations

from datetime import timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.database  # noqa: F401
import app.db_models  # noqa: F401
from app.database import Base
from app.db_models import (
    AgentApproval,
    AgentSession,
    HarnessInsight,
    Project,
    RunBatch,
    TestCase,
    TestRun,
    User,
)
from app.services import harness_insights as insights
from app.services.llm_json import LLMUnavailable
from app.tz import now as tz_now


@pytest_asyncio.fixture
async def insight_env(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(app.database, "AsyncSessionLocal", maker)
    async with maker() as db:
        p1 = Project(name="洞察项目一", base_url="http://127.0.0.1:8002")
        p2 = Project(name="洞察项目二", base_url="http://127.0.0.1:8002")
        db.add_all([p1, p2])
        await db.flush()
        admin = User(username="insight-admin", password_hash="x", role="admin", status="active")
        member = User(username="insight-member", password_hash="x", role="tester", status="active", project_ids=[p1.id])
        db.add_all([admin, member])
        await db.flush()
        ui_case = TestCase(project_id=p1.id, project_case_number=1, name="登录页", case_kind="ui")
        api_case = TestCase(project_id=p1.id, project_case_number=2, name="健康检查", case_kind="api")
        db.add_all([ui_case, api_case])
        await db.flush()
        failed = RunBatch(
            project_id=p1.id,
            name="失败批次",
            status="failed",
            total_cases=2,
            passed=0,
            failed=2,
            failure_summary={"env": 1, "assertion": 1},
        )
        passed = RunBatch(
            project_id=p1.id,
            name="通过批次",
            status="passed",
            total_cases=1,
            passed=1,
            failed=0,
            failure_summary={},
        )
        other = RunBatch(
            project_id=p2.id,
            name="外部批次",
            status="failed",
            total_cases=1,
            passed=0,
            failed=1,
            failure_summary={"auth": 1},
        )
        db.add_all([failed, passed, other])
        await db.flush()
        run_ui = TestRun(
            case_id=ui_case.id,
            batch_id=failed.id,
            status="failed",
            failure_kind="assertion",
            failure_reason="断言失败: 期望 equals 200，实际为 401",
        )
        run_api = TestRun(
            case_id=api_case.id,
            batch_id=failed.id,
            status="failed",
            failure_kind="env",
            failure_reason="连接失败 (ConnectError)",
        )
        run_ok = TestRun(case_id=api_case.id, batch_id=passed.id, status="passed")
        db.add_all([run_ui, run_api, run_ok])
        session = AgentSession(
            id="insight-session-1",
            project_id=p1.id,
            created_by=admin.id,
            title="洞察会话",
            goal="测试页面洞察",
            status="running",
            surface="tasks",
        )
        db.add(session)
        await db.flush()
        db.add(
            AgentApproval(
                session_id=session.id,
                event_seq=1,
                tool_name="platform_case_create",
                arguments={"name": "新用例"},
                status="pending",
            )
        )
        await db.commit()
        ids = {
            "p1": p1.id,
            "p2": p2.id,
            "admin": admin.id,
            "member": member.id,
            "failed": failed.id,
            "passed": passed.id,
            "other": other.id,
            "run_ui": run_ui.id,
            "run_api": run_api.id,
        }
    yield {"maker": maker, "ids": ids}
    await engine.dispose()


async def _user(db, uid):
    return await db.get(User, uid)


@pytest.mark.asyncio
async def test_page_digest_refresh_uses_llm_then_cache_and_stale(insight_env, monkeypatch):
    calls: list[tuple] = []

    async def fake_call_json(system, payload, **kwargs):
        calls.append((system, payload, kwargs))
        return {
            "summary": "LLM 摘要：失败批次需关注。",
            "highlights": ["要点一", "要点二"],
            "actions": [{"label": "查看报告", "kind": "navigate", "target": "/harness/reports", "reason": "失败"}],
        }

    monkeypatch.setattr(insights, "call_json", fake_call_json)
    ids = insight_env["ids"]
    async with insight_env["maker"]() as db:
        admin = await _user(db, ids["admin"])
        first = await insights.get_page_digest(db, project_id=ids["p1"], surface="reports", user=admin, refresh=True)
        assert first["source"] == "llm"
        assert first["summary"].startswith("LLM 摘要")
        assert first["stale"] is False
        assert [a["label"] for a in first["actions"]] == ["查看报告"]
        assert len(calls) == 1
        assert calls[0][2].get("timeout_s") == 20

        cached = await insights.get_page_digest(db, project_id=ids["p1"], surface="reports", user=admin, refresh=False)
        assert cached["source"] == "llm"
        assert cached["summary"] == first["summary"]
        assert cached["stale"] is False
        assert len(calls) == 1, "读路径不得再次调用 LLM"

        row = (
            await db.execute(
                select(HarnessInsight).where(
                    HarnessInsight.project_id == ids["p1"],
                    HarnessInsight.surface == "reports",
                    HarnessInsight.kind == insights.DIGEST_KIND,
                )
            )
        ).scalars().one()
        # 缓存 TTL ~300s
        assert 250 <= (row.expires_at - row.generated_at).total_seconds() <= 310
        row.expires_at = tz_now() - timedelta(seconds=1)
        await db.commit()

        stale = await insights.get_page_digest(db, project_id=ids["p1"], surface="reports", user=admin, refresh=False)
        assert stale["stale"] is True
        assert stale["summary"] == first["summary"]
        assert len(calls) == 1, "过期缓存读路径也不得调用 LLM"

        refreshed = await insights.get_page_digest(db, project_id=ids["p1"], surface="reports", user=admin, refresh=True)
        assert refreshed["stale"] is False
        assert refreshed["source"] == "llm"
        assert len(calls) == 2


@pytest.mark.asyncio
async def test_page_digest_rule_fallback_and_llm_unavailable(insight_env, monkeypatch):
    ids = insight_env["ids"]
    async with insight_env["maker"]() as db:
        admin = await _user(db, ids["admin"])

        async def unavailable(*args, **kwargs):
            raise LLMUnavailable("no model configured")

        monkeypatch.setattr(insights, "call_json", unavailable)
        tasks = await insights.get_page_digest(db, project_id=ids["p1"], surface="tasks", user=admin, refresh=True)
        assert tasks["source"] == "rule"
        assert tasks["model"] is None
        assert "运行中 1" in tasks["summary"]
        assert "1 项待审批" in tasks["summary"]
        assert any("审批" in a.get("label", "") for a in tasks["actions"])

        cases = await insights.get_page_digest(db, project_id=ids["p1"], surface="cases", user=admin, refresh=True)
        assert cases["source"] == "rule"
        assert "用例资产" in cases["summary"]

        execution = await insights.get_page_digest(db, project_id=ids["p1"], surface="execution", user=admin, refresh=True)
        assert execution["source"] == "rule"
        assert "批次" in execution["summary"]

    # 非 admin 不允许读取设置域；无项目权限不允许读项目摘要
    async with insight_env["maker"]() as db:
        member = await _user(db, ids["member"])
        with pytest.raises(HTTPException) as exc:
            await insights.get_page_digest(db, project_id=ids["p1"], surface="settings", user=member, refresh=False)
        assert exc.value.status_code == 403
        with pytest.raises(HTTPException) as exc2:
            await insights.get_page_digest(db, project_id=ids["p2"], surface="reports", user=member, refresh=False)
        assert exc2.value.status_code == 403
        # admin 可读设置域（规则模式不依赖 AI 配置）
        admin = await _user(db, ids["admin"])
        settings = await insights.get_page_digest(db, project_id=None, surface="settings", user=admin, refresh=True)
        assert settings["surface"] == "settings"
        assert settings["source"] in ("rule", "llm")
        assert "模型" in settings["summary"]


@pytest.mark.asyncio
async def test_analyse_batch_sanitizes_fake_runs_and_caches(insight_env, monkeypatch):
    calls: list[dict] = []

    async def fake_call_json(system, payload, **kwargs):
        calls.append(payload)
        return {
            "verdict": "失败由断言不符与环境连通性共同导致。",
            "failures": [
                {"run_id": insight_env["ids"]["run_ui"], "root_cause": "断言期望 200 实际 401", "suggestion": "更新登录态"},
                {"run_id": 999999, "root_cause": "编造的 run", "suggestion": "不应保留"},
                {"run_id": "not-a-run", "root_cause": "坏数据"},
            ],
            "actions": [{"label": "转回归用例", "tool": "platform_report_to_case", "args": {"batch_id": 1}, "reason": "沉淀"}],
            "confidence": 1.7,
        }

    monkeypatch.setattr(insights, "call_json", fake_call_json)
    ids = insight_env["ids"]
    async with insight_env["maker"]() as db:
        admin = await _user(db, ids["admin"])
        first = await insights.analyse_batch(db, batch_id=ids["failed"], user=admin, refresh=True)
        assert first["source"] == "llm"
        assert first["confidence"] == 1.0
        assert first["verdict"].startswith("失败由")
        assert [f["run_id"] for f in first["failures"]] == [ids["run_ui"]]
        assert first["failures"][0]["evidence_ids"] == [f"run:{ids['run_ui']}"]
        assert first["failures"][0]["failure_kind"] == "assertion"
        assert len(calls) == 1
        # 发给模型的证据只包含真实失败 run
        assert {r["run_id"] for r in calls[0]["failed_runs"]} == {ids["run_ui"], ids["run_api"]}
        row = (
            await db.execute(
                select(HarnessInsight).where(
                    HarnessInsight.entity_id == str(ids["failed"]),
                    HarnessInsight.kind == insights.ANALYSIS_KIND,
                )
            )
        ).scalars().one()
        assert 1700 <= (row.expires_at - row.generated_at).total_seconds() <= 1900

        second = await insights.analyse_batch(db, batch_id=ids["failed"], user=admin, refresh=False)
        assert second["source"] == "llm"
        assert second["verdict"] == first["verdict"]
        assert len(calls) == 1, "缓存命中不得再次调用 LLM"


@pytest.mark.asyncio
async def test_analyse_batch_rule_fallback_and_permissions(insight_env, monkeypatch):
    ids = insight_env["ids"]
    async with insight_env["maker"]() as db:
        admin = await _user(db, ids["admin"])
        member = await _user(db, ids["member"])

        async def unavailable(*args, **kwargs):
            raise LLMUnavailable("no model")

        monkeypatch.setattr(insights, "call_json", unavailable)
        failed = await insights.analyse_batch(db, batch_id=ids["failed"], user=admin, refresh=True)
        assert failed["source"] == "rule"
        assert failed["model"] is None
        assert "失败 2 条" in failed["verdict"]
        assert len(failed["failures"]) == 2
        by_run = {f["run_id"]: f for f in failed["failures"]}
        assert by_run[ids["run_ui"]]["failure_kind"] == "assertion"
        assert "期望 equals 200" in by_run[ids["run_ui"]]["root_cause"]
        assert by_run[ids["run_ui"]]["evidence_ids"] == [f"run:{ids['run_ui']}"]
        assert by_run[ids["run_api"]]["failure_kind"] == "env"
        actions = {a.get("tool") for a in failed["actions"]}
        assert {"platform_report_to_case", "platform_report_to_defect"} <= actions

        passed = await insights.analyse_batch(db, batch_id=ids["passed"], user=admin, refresh=True)
        assert passed["source"] == "rule"
        assert passed["failures"] == []
        assert "未发现失败" in passed["verdict"]

        # 跨项目用户不可分析：404
        with pytest.raises(HTTPException) as exc:
            await insights.analyse_batch(db, batch_id=ids["other"], user=member, refresh=False)
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc2:
            await insights.report_detail(db, member, ids["other"])
        assert exc2.value.status_code == 404


@pytest.mark.asyncio
async def test_report_list_and_detail_include_failure_data(insight_env, monkeypatch):
    ids = insight_env["ids"]
    async with insight_env["maker"]() as db:
        admin = await _user(db, ids["admin"])

        async def fake_analysis(system, payload, **kwargs):
            assert payload["failed_runs"], "应给模型提供真实失败证据"
            return {
                "verdict": "失败集中于鉴权过期与断言不符。",
                "failures": [
                    {"run_id": ids["run_ui"], "root_cause": "断言不符", "suggestion": "修复页面"},
                    {"run_id": 999999, "root_cause": "虚构", "suggestion": "应剔除"},
                ],
                "actions": [],
                "confidence": 0.9,
            }

        monkeypatch.setattr(insights, "call_json", fake_analysis)
        await insights.analyse_batch(db, batch_id=ids["failed"], user=admin, refresh=True)

        listed = await insights.report_list(db, admin, project_id=ids["p1"], page=1, size=10)
        assert listed["total"] == 2
        by_id = {item["id"]: item for item in listed["items"]}
        failed_item = by_id[ids["failed"]]
        assert failed_item["failure_kinds"] == ["env", "assertion"]
        assert failed_item["latest_analysis"]["verdict"].startswith("失败集中于")
        assert failed_item["latest_analysis"]["source"] == "llm"
        assert by_id[ids["passed"]]["latest_analysis"] is None

        detail = await insights.report_detail(db, admin, ids["failed"])
        assert detail["batch_id"] == ids["failed"]
        assert detail["failure_summary"] == {"env": 1, "assertion": 1}
        assert {r["run_id"] for r in detail["failed_runs"]} == {ids["run_ui"], ids["run_api"]}
        assert detail["runs"][0]["case_name"]
        assert detail["analysis"]["source"] == "llm"
        assert [f["run_id"] for f in detail["analysis"]["failures"]] == [ids["run_ui"]]
        assert detail["project_name"] == "洞察项目一"
