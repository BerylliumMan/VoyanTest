"""094：统一批次生命周期 —— 收尾幂等、暂停等待、异常收敛。"""

from __future__ import annotations

import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app import database
from app.models.auth import User
from app.models.batch import RunBatch, TestRun
from app.models.notification import Notification
from app.models.project import Project
from app.services.batch_finalize import finalize_batch
from app.services.batch_lifecycle import run_batch_and_finalize
from app.tz import now as tz_now


@pytest_asyncio.fixture
async def env(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.db_models  # noqa: F401
    from app.database import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", maker)
    async with maker() as db:
        project = Project(name="094 项目")
        db.add(project)
        await db.flush()
        user = User(
            username="lifecycle", password_hash="x", role="tester",
            status="active", project_ids=[project.id],
        )
        db.add(user)
        await db.flush()
        yield {"maker": maker, "project": project, "user": user}
    await engine.dispose()


async def _add_batch(env, *, status="running", finished=False):
    async with env["maker"]() as db:
        batch = RunBatch(
            project_id=env["project"].id,
            name="生命周期批次",
            status=status,
            total_cases=1,
            passed=1 if status == "passed" else 0,
            failed=1 if status == "failed" else 0,
            started_at=tz_now(),
            finished_at=tz_now() if finished else None,
        )
        db.add(batch)
        await db.flush()
        run = TestRun(
            batch_id=batch.id,
            status="passed" if status == "passed" else "failed",
            failure_kind=None if status == "passed" else "unknown",
            failure_reason=None if status == "passed" else "boom",
            start_time=tz_now(),
            end_time=tz_now(),
        )
        db.add(run)
        await db.commit()
        return batch.id, run.id


async def _notifications(env):
    async with env["maker"]() as db:
        return (await db.execute(select(func.count(Notification.id)))).scalar_one()


@pytest.mark.asyncio
async def test_finalize_is_idempotent(env):
    batch_id, _ = await _add_batch(env, status="passed", finished=True)

    first = await finalize_batch(batch_id, env["user"].id)
    assert first is not None
    assert first["summary"]["total"] == 1
    assert await _notifications(env) == 1

    # 第二次（定时恢复/外层 finally/重试任务）直接跳过，不重复通知/重试
    second = await finalize_batch(batch_id, env["user"].id)
    assert second is None
    assert await _notifications(env) == 1

    async with env["maker"]() as db:
        batch = await db.get(RunBatch, batch_id)
        assert batch.finalized_at is not None


@pytest.mark.asyncio
async def test_paused_batch_waits_until_finished(env):
    batch_id, _ = await _add_batch(env, status="paused", finished=False)
    task = asyncio.create_task(
        finalize_batch(batch_id, env["user"].id, max_wait_seconds=5, poll_interval=0.05)
    )
    await asyncio.sleep(0.25)
    assert not task.done()
    async with env["maker"]() as db:
        batch = await db.get(RunBatch, batch_id)
        assert batch.finalized_at is None

    # 批次真正结束后才收尾
    async with env["maker"]() as db:
        batch = await db.get(RunBatch, batch_id)
        batch.status = "passed"
        batch.finished_at = tz_now()
        await db.commit()
    result = await asyncio.wait_for(task, timeout=3)
    assert result is not None and result["summary"]["total"] == 1
    assert await _notifications(env) == 1


@pytest.mark.asyncio
async def test_run_batch_and_finalize_normal(env):
    batch_id, _ = await _add_batch(env, status="running", finished=False)

    async def _exec() -> str:
        async with env["maker"]() as db:
            batch = await db.get(RunBatch, batch_id)
            batch.status = "passed"
            batch.finished_at = tz_now()
            await db.commit()
        return "done"

    result = await run_batch_and_finalize(
        batch_id, _exec(), user_id=env["user"].id, max_wait_seconds=3
    )
    assert result == "done"
    assert await _notifications(env) == 1
    async with env["maker"]() as db:
        batch = await db.get(RunBatch, batch_id)
        assert batch.finalized_at is not None
        assert batch.failure_summary["total"] == 1


@pytest.mark.asyncio
async def test_run_batch_and_finalize_converges_on_exception(env):
    batch_id, run_id = await _add_batch(env, status="running", finished=False)

    async def _exec() -> None:
        raise RuntimeError("executor exploded")

    with pytest.raises(RuntimeError, match="executor exploded"):
        await run_batch_and_finalize(
            batch_id, _exec(), user_id=env["user"].id, max_wait_seconds=3
        )

    # 任务异常：批次被收敛为终态并完成收尾，不会永久停在 running
    async with env["maker"]() as db:
        batch = await db.get(RunBatch, batch_id)
        assert batch.status == "failed"
        assert batch.finished_at is not None
        assert batch.finalized_at is not None
        run = await db.get(TestRun, run_id)
        assert run.status == "failed"
    assert await _notifications(env) == 1


@pytest.mark.asyncio
async def test_cancel_during_converge_skips_finalize(env, monkeypatch):
    """094 回归：取消恰好落在异常收敛的 await 上时，不得再进入收尾等待。"""
    import app.services.batch_lifecycle as lc

    batch_id, _ = await _add_batch(env, status="running", finished=False)
    started = asyncio.Event()

    async def _slow_converge(_batch_id: int) -> None:
        started.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(lc, "_converge_failed_batch", _slow_converge)

    async def _exec() -> None:
        raise RuntimeError("executor exploded")

    task = asyncio.create_task(
        run_batch_and_finalize(
            batch_id, _exec(), user_id=env["user"].id, max_wait_seconds=30
        )
    )
    await asyncio.wait_for(started.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2)

    # 被取消时跳过收尾：批次未被认领，留给启动恢复/下一次收尾处理
    async with env["maker"]() as db:
        batch = await db.get(RunBatch, batch_id)
        assert batch.finalized_at is None
    assert await _notifications(env) == 0
