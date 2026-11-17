"""062：worker 身份、心跳与存活判定。

调度/恢复在多进程下必须知道批次属于哪个 worker，并且只在 owner 心跳过期时
才接管，避免重启恢复误杀其他 worker 正在跑的任务。
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import uuid
from datetime import timedelta

from sqlalchemy import select, text

from app import db_models
from app.config import get_settings
from app.tz import now as tz_now

logger = logging.getLogger(__name__)

HOSTNAME = socket.gethostname()
WORKER_ID = f"{HOSTNAME}:{os.getpid()}:{uuid.uuid4().hex[:8]}"

_heartbeat_task: asyncio.Task | None = None


async def heartbeat_once(db, *, worker_id: str | None = None) -> None:
    wid = worker_id or WORKER_ID
    row = await db.scalar(
        select(db_models.WorkerHeartbeat).where(db_models.WorkerHeartbeat.worker_id == wid)
    )
    now = tz_now()
    if row is None:
        db.add(db_models.WorkerHeartbeat(
            worker_id=wid, hostname=HOSTNAME, pid=os.getpid(),
            status="live", started_at=now, heartbeat_at=now,
        ))
    else:
        row.heartbeat_at = now
        row.status = "live"
    await db.commit()


async def _heartbeat_loop() -> None:
    from app.database import AsyncSessionLocal

    interval = max(1, int(getattr(get_settings(), "worker_heartbeat_sec", 10) or 10))
    while True:
        try:
            async with AsyncSessionLocal() as db:
                await heartbeat_once(db)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 心跳失败不应杀死任务
            logger.warning("worker 心跳写入失败", exc_info=True)
        await asyncio.sleep(interval)


async def start_worker_heartbeat() -> None:
    global _heartbeat_task
    if _heartbeat_task is None or _heartbeat_task.done():
        _heartbeat_task = asyncio.create_task(_heartbeat_loop(), name="worker-heartbeat")


async def mark_worker_dead() -> None:
    from app.database import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as db:
            row = await db.scalar(
                select(db_models.WorkerHeartbeat).where(
                    db_models.WorkerHeartbeat.worker_id == WORKER_ID
                )
            )
            if row is not None:
                row.status = "dead"
                await db.commit()
    except Exception:  # noqa: BLE001 - 退出阶段尽力而为
        logger.debug("标记 worker dead 失败", exc_info=True)


async def stop_worker_heartbeat(*, mark_dead: bool = True) -> None:
    global _heartbeat_task
    task = _heartbeat_task
    _heartbeat_task = None
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
    if mark_dead:
        await mark_worker_dead()


async def cleanup_dead_local_workers(db) -> int:
    """同主机上进程已不存在的心跳立即标死，便于重启后立刻恢复。"""
    rows = (await db.execute(
        select(db_models.WorkerHeartbeat).where(db_models.WorkerHeartbeat.hostname == HOSTNAME)
    )).scalars().all()
    killed = 0
    now = tz_now()
    for row in rows:
        if row.worker_id == WORKER_ID or row.status == "dead":
            continue
        try:
            os.kill(int(row.pid), 0)
            continue
        except OSError:
            row.status = "dead"
            row.heartbeat_at = now - timedelta(days=1)
            killed += 1
    if killed:
        await db.commit()
    return killed


async def is_worker_alive(db, worker_id: str | None, *, lease_sec: int | None = None) -> bool:
    if not worker_id:
        return False
    lease = int(lease_sec or getattr(get_settings(), "worker_lease_sec", 40) or 40)
    row = await db.scalar(
        select(db_models.WorkerHeartbeat).where(db_models.WorkerHeartbeat.worker_id == worker_id)
    )
    if row is None or row.status == "dead" or row.heartbeat_at is None:
        return False
    hb = row.heartbeat_at
    if hb.tzinfo is None:
        hb = hb.replace(tzinfo=tz_now().tzinfo)
    return hb >= tz_now() - timedelta(seconds=lease)
