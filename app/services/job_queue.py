"""062：数据库任务队列。

PostgreSQL 使用 ``FOR UPDATE SKIP LOCKED`` 原子抢占；SQLite（单测）退化为
条件更新。默认不启用，避免改变现有执行路径。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select, update

from app import db_models
from app.tz import now as tz_now


async def enqueue(db, kind: str, payload: dict, *, priority: int = 0) -> int:
    job = db_models.QueuedJob(kind=kind, payload=payload, priority=priority)
    db.add(job)
    await db.commit()
    await db.refresh(job)
    return int(job.id)


async def claim_next(db, worker_id: str):
    stmt = (
        select(db_models.QueuedJob)
        .where(db_models.QueuedJob.status == "queued")
        .order_by(db_models.QueuedJob.priority.desc(), db_models.QueuedJob.id.asc())
        .limit(1)
    )
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    job = await db.scalar(stmt)
    if job is None:
        return None
    now = tz_now()
    # 条件更新保证同一 job 只被一个 worker 抢到（SQLite 也适用）
    result = await db.execute(
        update(db_models.QueuedJob)
        .where(db_models.QueuedJob.id == job.id, db_models.QueuedJob.status == "queued")
        .values(status="running", owner_worker_id=worker_id, started_at=now,
                attempts=db_models.QueuedJob.attempts + 1)
    )
    await db.commit()
    if result.rowcount == 0:
        return None
    await db.refresh(job)
    return job


async def complete(db, job_id: int, result: dict | None = None) -> None:
    await db.execute(
        update(db_models.QueuedJob).where(db_models.QueuedJob.id == job_id).values(
            status="done", finished_at=tz_now(), error=None,
            result=result,
        )
    )
    await db.commit()


async def fail(db, job_id: int, error: str, *, retry: bool = False) -> None:
    values = {"status": "queued" if retry else "failed", "error": str(error)[:2000]}
    if not retry:
        values["finished_at"] = tz_now()
    await db.execute(
        update(db_models.QueuedJob).where(db_models.QueuedJob.id == job_id).values(**values)
    )
    await db.commit()
