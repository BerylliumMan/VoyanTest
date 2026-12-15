"""062：批次控制跨进程存储。"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app import db_models


async def request_stop(db, batch_id: int) -> None:
    row = await db.scalar(select(db_models.BatchControl).where(db_models.BatchControl.batch_id == batch_id))
    if row is None:
        db.add(db_models.BatchControl(batch_id=batch_id, stop_requested=1))
    else:
        row.stop_requested = 1
    await db.commit()


async def request_pause(db, batch_id: int) -> None:
    row = await db.scalar(select(db_models.BatchControl).where(db_models.BatchControl.batch_id == batch_id))
    if row is None:
        db.add(db_models.BatchControl(batch_id=batch_id, pause_requested=1))
    else:
        row.pause_requested = 1
    await db.commit()


async def clear_pause(db, batch_id: int) -> None:
    row = await db.scalar(select(db_models.BatchControl).where(db_models.BatchControl.batch_id == batch_id))
    if row is not None:
        row.pause_requested = 0
        await db.commit()


async def is_pause_requested(db, batch_id: int) -> bool:
    row = await db.scalar(select(db_models.BatchControl.pause_requested).where(db_models.BatchControl.batch_id == batch_id))
    return bool(row)


async def is_stop_requested(db, batch_id: int) -> bool:
    row = await db.scalar(select(db_models.BatchControl.stop_requested).where(db_models.BatchControl.batch_id == batch_id))
    return bool(row)


async def is_stopped_any(batch_id: int) -> bool:
    """093：判断停止——内存标记或 DB 控制表（跨进程 worker）。"""
    from app import execution_control
    from app.database import AsyncSessionLocal

    if execution_control.is_stopped(batch_id):
        return True
    if not batch_id:
        return False
    try:
        async with AsyncSessionLocal() as db:
            return await is_stop_requested(db, batch_id)
    except Exception:  # noqa: BLE001 - 控制表不可用时退回内存标记
        return False


async def wait_if_paused_or_stopped(batch_id: int, *, poll_interval: float = 1.0) -> bool:
    """093：跨进程暂停/停止协作。阻塞到恢复或停止；返回 True 表示已停止。

    - 同进程暂停：由 execution_control.wait_if_paused 阻塞；
    - 其他进程（API/客户端）暂停：轮询 control_store.pause_requested；
    - 停止：内存标记或 control_store.stop_requested 任一为真。
    """
    from app import execution_control
    from app.database import AsyncSessionLocal

    await execution_control.wait_if_paused(batch_id)
    if not batch_id:
        return execution_control.is_stopped(batch_id)
    while True:
        if execution_control.is_stopped(batch_id):
            return True
        try:
            async with AsyncSessionLocal() as db:
                if await is_stop_requested(db, batch_id):
                    return True
                paused = await is_pause_requested(db, batch_id)
        except Exception:  # noqa: BLE001 - 控制表不可用时退回内存行为
            return False
        if not paused:
            return False
        await asyncio.sleep(poll_interval)
        await execution_control.wait_if_paused(batch_id)
