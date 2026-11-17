"""062：数据库任务队列。

PostgreSQL 使用 ``FOR UPDATE SKIP LOCKED`` 原子抢占；SQLite（单测）退化为
条件更新。默认不启用，避免改变现有执行路径。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select, update

from app import db_models
from app.config import get_settings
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


async def reclaim_stale(db, *, worker_id: str, lease_sec: int | None = None) -> int:
    """067：回收失联 worker 的 running 任务。

    任务一旦被 worker 领取并开始执行，重跑可能产生重复 run/用例，因此这里把
    任务标失败，由 recovery 同步收敛对应批次；只回收 owner 心跳真的过期的任务。
    """
    from app.services.worker_registry import is_worker_alive

    settings = get_settings()
    running = (await db.execute(
        select(db_models.QueuedJob).where(
            db_models.QueuedJob.status == "running",
            db_models.QueuedJob.owner_worker_id.is_not(None),
        )
    )).scalars().all()
    reclaimed = 0
    for job in running:
        if job.owner_worker_id == worker_id:
            continue
        try:
            alive = await is_worker_alive(db, job.owner_worker_id, lease_sec=lease_sec)
        except Exception:  # noqa: BLE001 - 查询失败下轮再试
            alive = True
        if alive:
            continue
        await db.execute(
            update(db_models.QueuedJob).where(db_models.QueuedJob.id == job.id).values(
                status="failed", finished_at=tz_now(),
                error=f"worker {job.owner_worker_id} 心跳过期，任务已回收（attempt {job.attempts}）",
            )
        )
        reclaimed += 1
    if reclaimed:
        await db.commit()
    return reclaimed


async def fail(db, job_id: int, error: str, *, retry: bool = False) -> None:
    values = {"status": "queued" if retry else "failed", "error": str(error)[:2000]}
    if not retry:
        values["finished_at"] = tz_now()
    await db.execute(
        update(db_models.QueuedJob).where(db_models.QueuedJob.id == job_id).values(**values)
    )
    await db.commit()
