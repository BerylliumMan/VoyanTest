import pytest
import pytest_asyncio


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


@pytest.mark.asyncio
async def test_enqueue_claim_complete(db):
    from app.services import job_queue

    await job_queue.enqueue(db, "batch", {"batch_id": 1}, priority=5)
    job = await job_queue.claim_next(db, "w1")
    assert job is not None and job.status == "running" and job.owner_worker_id == "w1"
    assert await job_queue.claim_next(db, "w2") is None
    await job_queue.complete(db, job.id, {"cases_created": 3})
    row = await db.get(type(job), job.id)
    assert row.status == "done"
    assert row.result == {"cases_created": 3}


@pytest.mark.asyncio
async def test_failed_job_can_retry(db):
    from app.services import job_queue

    job_id = await job_queue.enqueue(db, "batch", {"batch_id": 1})
    job = await job_queue.claim_next(db, "w1")
    await job_queue.fail(db, job.id, "boom", retry=True)
    row = await db.get(type(job), job_id)
    assert row.status == "queued"
