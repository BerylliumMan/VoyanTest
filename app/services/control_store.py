"""062：批次控制跨进程存储。"""

from __future__ import annotations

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
