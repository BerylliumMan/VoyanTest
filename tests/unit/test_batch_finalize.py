"""049：批次收尾（汇总 → 自动重试 → 分级通知）集成测试（本地 sqlite）。"""

import asyncio
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.db_models  # noqa: F401 - 注册全部 ORM 模型
import app.database as db_mod
from app.database import Base
from app.models.batch import RunBatch, TestRun as RunRow
from app.models.project import Project
from app.services.batch_finalize import finalize_batch
from app.tz import now as tz_now


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


@pytest_asyncio.fixture
async def project_id(db):
    project = Project(name="finalize-demo")
    db.add(project)
    await db.commit()
    await db.refresh(project)
    return project.id


@pytest.fixture
def patched_session(monkeypatch, db):
    """让服务里的 AsyncSessionLocal 指向测试库，并桩掉真实执行器。"""
    from app.routers.testcase import execution as exec_pkg

    maker = async_sessionmaker(db.bind, expire_on_commit=False)
    monkeypatch.setattr(db_mod, "AsyncSessionLocal", maker)

    async def fake_run(case_ids, project_id_, *, batch_id=None, dataset_group_filter=None, **kw):
        async with maker() as session:
            batch = await session.get(RunBatch, batch_id)
            if batch is not None:
                batch.status = "passed"
                batch.passed = len(list(case_ids))
                batch.finished_at = tz_now()
                await session.commit()

    monkeypatch.setattr(exec_pkg, "run_batch_test_cases", fake_run)
    return maker


async def _make_batch(db, project_id, *, status="failed", auto_retry=False, name="回归批次"):
    batch = RunBatch(
        project_id=project_id,
        name=name,
        status=status,
        total_cases=2,
        passed=0 if status == "failed" else 2,
        failed=2 if status == "failed" else 0,
        auto_retry=auto_retry,
        finished_at=tz_now(),
    )
    db.add(batch)
    await db.commit()
    await db.refresh(batch)
    return batch


async def _add_failed_run(db, batch_id, case_id, kind="env"):
    db.add(
        RunRow(
            batch_id=batch_id,
            case_id=case_id,
            status="failed",
            failure_kind=kind,
            failure_reason="connect timeout",
            start_time=tz_now(),
            end_time=tz_now(),
            duration=1.0,
        )
    )
    await db.commit()


async def _notifications(db, batch_id):
    return (
        await db.execute(
            select(app.db_models.Notification).where(
                app.db_models.Notification.batch_id == batch_id
            )
        )
    ).scalars().all()


async def _wait_task():
    for _ in range(40):
        await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_env_failure_creates_retry_batch(db, project_id, patched_session):
    batch = await _make_batch(db, project_id)
    await _add_failed_run(db, batch.id, 101, "env")
    await _add_failed_run(db, batch.id, 102, "env")

    result = await finalize_batch(batch.id, user_id=7)
    assert result is not None
    retry = result["retry"]
    assert retry is not None

    child = await db.get(RunBatch, retry["batch_id"])
    assert child.auto_retry is True
    assert child.parent_batch_id == batch.id
    assert "环境重试" in (child.name or "")

    notifs = await _notifications(db, batch.id)
    assert notifs and notifs[-1].type == "info"
    assert "已自动重试" in notifs[-1].message

    # 后台重试任务收尾不报错
    await _wait_task()


@pytest.mark.asyncio
async def test_second_finalize_reuses_retry_batch(db, project_id, patched_session):
    batch = await _make_batch(db, project_id)
    await _add_failed_run(db, batch.id, 201, "env")

    first = await finalize_batch(batch.id, user_id=7)
    second = await finalize_batch(batch.id, user_id=7)

    # 094：finalize 幂等——已收尾的批次直接返回 None，不重复通知/重试
    assert first["retry"]["batch_id"] is not None
    assert second is None

    children = (
        await db.execute(
            select(RunBatch).where(
                RunBatch.parent_batch_id == batch.id,
                RunBatch.auto_retry.is_(True),
            )
        )
    ).scalars().all()
    assert len(children) == 1
    await _wait_task()


@pytest.mark.asyncio
async def test_retry_batch_that_still_fails_env_notifies_error(db, project_id, patched_session):
    batch = await _make_batch(db, project_id, auto_retry=True, name="回归批次 · 环境重试")
    await _add_failed_run(db, batch.id, 301, "env")

    result = await finalize_batch(batch.id, user_id=7)
    assert result["retry"] is None  # auto_retry 批次不再派生

    notifs = await _notifications(db, batch.id)
    assert notifs and notifs[-1].type == "error"
    assert "环境重试后仍失败" in notifs[-1].message


@pytest.mark.asyncio
async def test_triage_disabled_keeps_legacy_behavior(db, project_id, patched_session, monkeypatch):
    settings = SimpleNamespace(
        failure_triage_enabled=False,
        failure_notify_real_only=True,
        failure_auto_retry_enabled=True,
        failure_auto_retry_kinds=["env"],
        failure_auto_retry_max_cases=20,
    )
    monkeypatch.setattr("app.services.batch_finalize.get_settings", lambda: settings)

    batch = await _make_batch(db, project_id)
    await _add_failed_run(db, batch.id, 401, "env")

    result = await finalize_batch(batch.id, user_id=7)
    assert result["retry"] is None

    children = (
        await db.execute(
            select(RunBatch).where(RunBatch.parent_batch_id == batch.id)
        )
    ).scalars().all()
    assert children == []

    notifs = await _notifications(db, batch.id)
    assert notifs and notifs[-1].type == "error"
