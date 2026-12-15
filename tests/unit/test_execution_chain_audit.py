"""执行链审计回归：暂停中批次不得提前收尾；重启恢复覆盖 paused 批次与孤儿运行。"""
from __future__ import annotations

import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.db_models  # noqa: F401
from app.config import get_settings
from app.database import Base
from app.models.auth import User
from app.models.batch import RunBatch, TestRun
from app.models.project import Project
from app.services.batch_finalize import finalize_batch
from app.services.recovery import recover_interrupted_runs
from app.tz import now as tz_now
from core.runner._persistence import mark_run_failed, mark_run_skipped


@pytest_asyncio.fixture
async def env(monkeypatch, tmp_path):
    # 文件库：finalize 的后台任务与测试 session 并发读写，:memory: 共享单连接会互相干扰
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'audit.db'}", connect_args={"timeout": 10}
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    import app.database as db_mod

    monkeypatch.setattr(db_mod, "AsyncSessionLocal", maker)
    settings = get_settings()
    monkeypatch.setattr(settings, "failure_triage_enabled", True)
    monkeypatch.setattr(settings, "self_heal_enabled", False)
    async with maker() as db:
        project = Project(name="执行链审计")
        user = User(username="audit-u", password_hash="x", role="admin", status="active")
        db.add_all([project, user])
        await db.flush()
        await db.commit()
        yield {"maker": maker, "project": project, "user": user}


@pytest.mark.asyncio
async def test_finalize_waits_while_paused_then_completes(env):
    maker, project, user = env["maker"], env["project"], env["user"]
    import app.database as db_mod

    async with maker() as db:
        batch = RunBatch(
            project_id=project.id, name="暂停批次", status="paused",
            total_cases=2, passed=0, failed=0, created_at=tz_now(),
        )
        db.add(batch)
        await db.flush()
        r1 = TestRun(case_id=None, batch_id=batch.id, status="passed", start_time=tz_now(), end_time=tz_now())
        r2 = TestRun(case_id=None, batch_id=batch.id, status="pending")
        db.add_all([r1, r2])
        await db.commit()
        bid = batch.id

    task = asyncio.create_task(
        finalize_batch(bid, user.id, max_wait_seconds=5, poll_interval=0.05)
    )
    await asyncio.sleep(0.35)
    assert not task.done(), "暂停中的批次不应被提前收尾"
    async with maker() as db:
        row = await db.get(RunBatch, bid)
        assert row.failure_summary is None
        logs = (await db.execute(select(app.db_models.Notification))).scalars().all()
        assert logs == []

    # 恢复并完成
    async with maker() as db:
        batch = await db.get(RunBatch, bid)
        run2 = (await db.execute(select(TestRun).where(TestRun.batch_id == bid, TestRun.status == "pending"))).scalar_one()
        run2.status = "passed"
        run2.start_time = tz_now()
        run2.end_time = tz_now()
        batch.status = "passed"
        batch.passed = 2
        batch.finished_at = tz_now()
        await db.commit()

    result = await asyncio.wait_for(task, timeout=5)
    assert result is not None
    assert result["summary"]["total"] == 2
    assert result["summary"]["passed"] == 2
    async with maker() as db:
        row = await db.get(RunBatch, bid)
        assert row.failure_summary is not None
        notes = (await db.execute(select(app.db_models.Notification))).scalars().all()
        assert len(notes) == 1


@pytest.mark.asyncio
async def test_recovery_covers_paused_batch_and_orphan_run(env):
    maker, project = env["maker"], env["project"]
    async with maker() as db:
        batch = RunBatch(
            project_id=project.id, name="重启中的暂停批次", status="paused",
            total_cases=1, created_at=tz_now(), owner_worker_id=None,
        )
        db.add(batch)
        await db.flush()
        in_batch = TestRun(case_id=None, batch_id=batch.id, status="running", start_time=tz_now())
        orphan = TestRun(case_id=None, batch_id=None, status="running", start_time=tz_now())
        db.add_all([in_batch, orphan])
        await db.commit()
        bid, orphan_id = batch.id, orphan.id

    async with maker() as db:
        stats = await recover_interrupted_runs(db)
    assert stats["batches"] == 1
    assert stats["runs"] >= 2

    async with maker() as db:
        batch = await db.get(RunBatch, bid)
        assert batch.status == "failed" and batch.finished_at is not None
        run1 = await db.get(TestRun, in_batch.id)
        assert run1.status == "failed" and run1.failure_reason == "服务重启，执行被中断"
        orphan_row = await db.get(TestRun, orphan_id)
        assert orphan_row.status == "failed", "孤儿运行的恢复结果必须提交"
        assert orphan_row.failure_reason == "服务重启，执行被中断"


@pytest.mark.asyncio
async def test_terminal_run_not_overwritten_and_skipped_finalizes_batch(env):
    maker, project = env["maker"], env["project"]
    async with maker() as db:
        batch = RunBatch(
            project_id=project.id, name="终止态保护", status="running",
            total_cases=3, failed=1, created_at=tz_now(),
        )
        db.add(batch)
        await db.flush()
        cancelled = TestRun(
            case_id=None, batch_id=batch.id, status="cancelled",
            start_time=tz_now(), end_time=tz_now(),
        )
        failed = TestRun(
            case_id=None, batch_id=batch.id, status="failed",
            start_time=tz_now(), end_time=tz_now(),
        )
        pending = TestRun(case_id=None, batch_id=batch.id, status="pending")
        db.add_all([cancelled, failed, pending])
        await db.commit()
        bid, cancelled_id, pending_id = batch.id, cancelled.id, pending.id

    # 停止后的运行被并发异常路径再次标记失败：不得覆盖 cancelled，也不得累加失败数
    async with maker() as db:
        await mark_run_failed(db, cancelled_id, "worker 异常", batch_id=bid)
    async with maker() as db:
        row = await db.get(TestRun, cancelled_id)
        batch = await db.get(RunBatch, bid)
        assert row.status == "cancelled"
        assert batch.failed == 1

    # fail_fast 跳过剩余数据组：skipped 必须触发批次收尾，否则永远 running
    async with maker() as db:
        await mark_run_skipped(db, pending_id, "前序数据组失败（fail_fast）", batch_id=bid)
    async with maker() as db:
        row = await db.get(TestRun, pending_id)
        batch = await db.get(RunBatch, bid)
        assert row.status == "skipped"
        assert batch.status == "failed", f"跳过剩余组后批次应收尾，实际 {batch.status}"
        assert batch.finished_at is not None


@pytest.mark.asyncio
async def test_queue_worker_batch_exception_converges(env, monkeypatch):
    """worker 存活时，排队批次抛异常也必须收敛，不能永久 running。"""
    import app.services.queue_worker as qw
    import core.runner._orchestrator as orch

    async def _boom(*_a, **_kw):
        raise RuntimeError("浏览器启动失败")

    monkeypatch.setattr(orch, "run_batch_test_cases", _boom)

    maker, project = env["maker"], env["project"]
    async with maker() as db:
        batch = RunBatch(
            project_id=project.id, name="排队异常批次", status="running",
            total_cases=1, created_at=tz_now(), owner_worker_id="another-live-worker",
        )
        db.add(batch)
        await db.flush()
        run = TestRun(case_id=None, batch_id=batch.id, status="pending")
        db.add(run)
        await db.commit()
        bid = batch.id

    async with maker() as db:
        with pytest.raises(RuntimeError):
            await qw._handle_batch(
                db,
                {"batch_id": bid, "project_id": project.id, "case_ids": []},
            )

    async with maker() as db:
        batch = await db.get(RunBatch, bid)
        run = (await db.execute(select(TestRun).where(TestRun.batch_id == bid))).scalar_one()
        assert batch.status == "failed" and batch.finished_at is not None
        assert run.status == "failed"
