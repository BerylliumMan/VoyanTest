"""062：批次准入控制。

目标是在连接池/浏览器资源饱和前快速拒绝，而不是让请求排队 30 秒后失败。
统计口径使用数据库中的活跃批次，兼容后续多 worker。
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func, select

from app.config import get_settings
from app import db_models


async def _count_active_batches(db) -> int:
    result = await db.execute(
        select(func.count(db_models.RunBatch.id)).where(
            db_models.RunBatch.status.in_(("pending", "running"))
        )
    )
    return int(result.scalar() or 0)


async def _count_active_ui_batches(db) -> int:
    result = await db.execute(
        select(func.count(func.distinct(db_models.RunBatch.id)))
        .select_from(db_models.RunBatch)
        .join(db_models.TestRun, db_models.TestRun.batch_id == db_models.RunBatch.id)
        .join(db_models.TestCase, db_models.TestCase.id == db_models.TestRun.case_id)
        .where(
            db_models.RunBatch.status.in_(("pending", "running")),
            db_models.TestCase.case_kind != "api",
        )
    )
    return int(result.scalar() or 0)


async def _requested_kinds(db, case_ids: list[int]) -> set[str]:
    if not case_ids:
        return set()
    result = await db.execute(
        select(db_models.TestCase.case_kind).where(db_models.TestCase.id.in_(case_ids))
    )
    return {str(row[0] or "functional") for row in result.all()}


async def ensure_batch_admission(db, case_ids: list[int]) -> None:
    """超出活跃批次上限时抛 429；UI 批次单独限制。"""
    settings = get_settings()
    max_batches = int(getattr(settings, "max_active_batches", 16) or 16)
    max_ui = int(getattr(settings, "max_active_ui_batches", 6) or 6)

    active = await _count_active_batches(db)
    if active >= max_batches:
        raise HTTPException(
            status_code=429,
            detail=f"活跃批次已达上限（{max_batches}），请稍后重试",
        )

    kinds = await _requested_kinds(db, case_ids)
    if any(kind != "api" for kind in kinds):
        active_ui = await _count_active_ui_batches(db)
        if active_ui >= max_ui:
            raise HTTPException(
                status_code=429,
                detail=f"活跃 UI 批次已达上限（{max_ui}），请稍后重试",
            )
