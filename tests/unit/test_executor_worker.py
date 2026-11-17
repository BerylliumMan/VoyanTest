from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select, update


@pytest_asyncio.fixture
async def db():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    import app.db_models  # noqa: F401
    from app.database import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


async def _running_job(db, owner, batch_id):
    from app import db_models
    from app.services import job_queue
    from app.tz import now as tz_now

    job_id = await job_queue.enqueue(db, "batch", {"batch_id": batch_id})
    await db.execute(
        update(db_models.QueuedJob).where(db_models.QueuedJob.id == job_id).values(
            status="running", owner_worker_id=owner, started_at=tz_now()))
    await db.commit()
    return job_id


@pytest.mark.asyncio
async def test_reclaim_stale_job_when_owner_dead(db):
    from app import db_models
    from app.services import job_queue
    from app.services.worker_registry import heartbeat_once
    from app.tz import now as tz_now

    await heartbeat_once(db, worker_id="dead-worker")
    row = await db.scalar(select(db_models.WorkerHeartbeat).where(
        db_models.WorkerHeartbeat.worker_id == "dead-worker"))
    row.heartbeat_at = tz_now() - timedelta(minutes=5)
    await db.commit()
    job_id = await _running_job(db, "dead-worker", 1)
    n = await job_queue.reclaim_stale(db, worker_id="me")
    job = await db.get(db_models.QueuedJob, job_id)
    assert n == 1
    assert job.status == "failed"
    assert "心跳过期" in (job.error or "")


@pytest.mark.asyncio
async def test_reclaim_keeps_live_owner_job(db):
    from app import db_models
    from app.services import job_queue
    from app.services.worker_registry import heartbeat_once

    await heartbeat_once(db, worker_id="live-worker")
    job_id = await _running_job(db, "live-worker", 2)
    n = await job_queue.reclaim_stale(db, worker_id="me")
    job = await db.get(db_models.QueuedJob, job_id)
    assert n == 0
    assert job.status == "running"
