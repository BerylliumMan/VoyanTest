"""056 P0：启动恢复 —— 孤儿批次/运行收敛与轮次回填。"""

from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.models.batch import RunBatch, TestRun
from app.models.project import Project
from app.models.test_cycle import TestCycle, TestCycleItem
from app.models.test_plan import TestPlan, TestPlanItem
from app.models.testcase import TestCase
from app.services.recovery import recover_interrupted_runs
from app.tz import now as tz_now
from datetime import timedelta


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
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_recover_interrupted_batch_and_runs(db):
    project = Project(name="恢复项目")
    db.add(project)
    await db.flush()
    case = TestCase(project_id=project.id, name="用例A", project_case_number=1)
    db.add(case)
    await db.flush()

    batch = RunBatch(
        project_id=project.id, name="中断批次", status="running", total_cases=3,
        created_at=tz_now() - timedelta(minutes=5),
    )
    db.add(batch)
    await db.flush()
    passed = TestRun(case_id=case.id, batch_id=batch.id, status="passed", end_time=tz_now())
    running = TestRun(case_id=case.id, batch_id=batch.id, status="running", start_time=tz_now())
    pending = TestRun(case_id=case.id, batch_id=batch.id, status="pending")
    db.add_all([passed, running, pending])
    await db.commit()

    result = await recover_interrupted_runs(db)

    assert result == {"batches": 1, "runs": 2, "cycles": 0}
    await db.refresh(batch)
    assert batch.status == "failed"
    assert batch.finished_at is not None
    assert batch.passed == 1
    assert batch.failed == 2

    rows = (await db.execute(select(TestRun).where(TestRun.batch_id == batch.id))).scalars().all()
    by_status = {r.status for r in rows}
    assert by_status == {"passed", "failed"}
    for row in rows:
        if row.status == "failed":
            assert row.failure_reason == "服务重启，执行被中断"
            assert row.failure_kind == "unknown"
            assert row.end_time is not None

    # 幂等
    again = await recover_interrupted_runs(db)
    assert again == {"batches": 0, "runs": 0, "cycles": 0}


@pytest.mark.asyncio
async def test_recover_syncs_test_cycle(db):
    project = Project(name="轮次项目")
    db.add(project)
    await db.flush()
    case = TestCase(project_id=project.id, name="用例B", project_case_number=2)
    db.add(case)
    await db.flush()

    plan = TestPlan(project_id=project.id, name="计划", status="active", created_by=1)
    db.add(plan)
    await db.flush()
    item = TestPlanItem(plan_id=plan.id, case_id=case.id, case_name=case.name, status="in_progress")
    db.add(item)
    batch = RunBatch(
        project_id=project.id, name="轮次批次", status="running", total_cases=1,
        source="test_cycle", source_id=0,
        created_at=tz_now() - timedelta(minutes=5),
    )
    db.add(batch)
    await db.flush()
    cycle = TestCycle(
        plan_id=plan.id, project_id=project.id, name="第 1 轮", status="running",
        batch_id=batch.id,
    )
    db.add(cycle)
    await db.flush()
    batch.source_id = cycle.id
    db.add(TestCycleItem(cycle_id=cycle.id, plan_item_id=item.id, case_id=case.id, case_name=case.name))
    db.add(TestRun(case_id=case.id, batch_id=batch.id, status="running", start_time=tz_now()))
    await db.commit()

    result = await recover_interrupted_runs(db)

    assert result["batches"] == 1
    assert result["cycles"] == 1
    await db.refresh(cycle)
    await db.refresh(item)
    assert cycle.status == "completed"
    assert cycle.finished_at is not None
    assert item.status == "failed"


@pytest.mark.asyncio
async def test_recovery_skips_batch_owned_by_live_worker(db):
    from app.services.worker_registry import heartbeat_once

    project = Project(name="多进程恢复项目")
    db.add(project)
    await db.flush()
    batch = RunBatch(
        project_id=project.id, name="活跃批次", status="running", total_cases=0,
        owner_worker_id="live-worker-1",
    )
    db.add(batch)
    await db.flush()
    await heartbeat_once(db, worker_id="live-worker-1")

    result = await recover_interrupted_runs(db)
    assert result["batches"] == 0
    await db.refresh(batch)
    assert batch.status == "running"
