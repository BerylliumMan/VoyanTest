"""052：失败自愈闭环 —— 定位器清理、分析、受控重跑单测。"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio

from app.models.batch import RunBatch, TestRun
from app.models.project import Project
from app.models.testcase import TestCase, TestStep
from app.services import self_heal as heal
from app.tz import now as tz_now


def _report_file(step_order: int = 1) -> str:
    name = f"reports/unit-self-heal-{uuid.uuid4().hex}.json"
    with open(name, "w", encoding="utf-8") as fh:
        json.dump(
            {"steps": [{"step_order": step_order, "success": False, "error": "selector not found"}]},
            fh,
        )
    return name


@pytest_asyncio.fixture
async def db():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.db_models  # noqa: F401  注册全部模型
    from app.database import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session, maker
    await engine.dispose()


@pytest_asyncio.fixture
async def ctx(db):
    session, maker = db
    project = Project(name="自愈项目")
    session.add(project)
    await session.flush()
    case = TestCase(project_id=project.id, name="自愈用例", project_case_number=1)
    session.add(case)
    await session.flush()
    step = TestStep(
        case_id=case.id,
        step_order=1,
        description="点击提交",
        learned_locator={"name": "提交", "role": "button"},
        healed_selector="#old-submit",
    )
    batch = RunBatch(
        project_id=project.id,
        name="自愈批次",
        status="failed",
        total_cases=1,
        failed=1,
        started_at=tz_now(),
        finished_at=tz_now(),
    )
    session.add_all([step, batch])
    await session.flush()
    run = TestRun(
        case_id=case.id,
        batch_id=batch.id,
        status="failed",
        failure_kind="locator",
        failure_reason="元素定位失败",
        report_path=_report_file(1),
        start_time=tz_now(),
        end_time=tz_now(),
        duration=1.0,
    )
    session.add(run)
    await session.commit()
    return SimpleNamespace(session=session, maker=maker, project=project, case=case,
                           step=step, batch=batch, run=run)


@pytest.mark.asyncio
async def test_analyze_detects_locator_candidate(ctx):
    payload = await heal.analyze_run(ctx.session, ctx.run)
    assert payload["failure_kind"] == "locator"
    assert payload["can_auto_heal"] is True
    assert payload["candidates"][0]["step_id"] == ctx.step.id
    assert payload["retry_batch_id"] is None


@pytest.mark.asyncio
async def test_trigger_clears_and_schedules_retry(ctx, monkeypatch):
    calls = []

    async def fake_rerun(db, batch, **kwargs):
        calls.append(kwargs)
        return {"batch": SimpleNamespace(id=99), "total": 1, "case_ids": [ctx.case.id]}

    monkeypatch.setattr(heal, "create_rerun_batch", fake_rerun)
    payload = await heal.trigger_self_heal(ctx.session, ctx.run, user_id=1, triggered_by="tester")
    assert payload["cleared"] == 1
    assert payload["retry_batch_id"] == 99
    await ctx.session.refresh(ctx.step)
    assert ctx.step.learned_locator is None and ctx.step.healed_selector is None
    assert calls and calls[0]["only_case_ids"] == {ctx.case.id}
    assert calls[0]["kinds"] == {"locator"} and calls[0]["auto_retry"] is True


@pytest.mark.asyncio
async def test_no_candidate_for_assertion(ctx):
    ctx.run.failure_kind = "assertion"
    await ctx.session.commit()
    payload = await heal.analyze_run(ctx.session, ctx.run)
    assert payload["can_auto_heal"] is False
    assert payload["candidates"] == []


@pytest.mark.asyncio
async def test_maybe_self_heal_skips_retry_batch(ctx, monkeypatch):
    import app.database as db_mod

    monkeypatch.setattr(db_mod, "AsyncSessionLocal", ctx.maker)
    monkeypatch.setattr(heal.get_settings(), "self_heal_enabled", True)

    async def fake_rerun(db, batch, **kwargs):
        return {"batch": SimpleNamespace(id=100), "total": 1, "case_ids": [ctx.case.id]}

    monkeypatch.setattr(heal, "create_rerun_batch", fake_rerun)

    summary = {}
    info = await heal.maybe_self_heal(ctx.batch.id, summary=summary, user_id=1)
    assert info["retry_batch_id"] == 100
    assert summary["self_heal"]["cases"] == 1

    ctx.run.learned_locator = None
    ctx.run.failure_kind = "locator"
    ctx.step.learned_locator = {"name": "提交"}
    await ctx.session.commit()
    ctx.batch.auto_retry = True
    await ctx.session.commit()
    assert await heal.maybe_self_heal(ctx.batch.id, summary={}, user_id=1) is None
