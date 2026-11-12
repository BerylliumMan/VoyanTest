"""启动恢复：收敛服务重启后遗留的批次/运行状态（056 P0）。

后台执行任务只存在于进程内，服务重启会直接丢失。若不处理，
run_batches 会永久停留在 running，test_runs 停留在 pending/running，
报告与测试计划轮次都无法结束。

单实例假设：当前部署固定 APP_WORKERS=1；多实例需要租约/心跳，不在本期。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import func, select

from app import db_models
from app.tz import now as tz_now

logger = logging.getLogger(__name__)

_ACTIVE_RUN_STATUSES = ("pending", "running")
_TERMINAL_RUN_STATUSES = ("passed", "failed", "skipped", "cancelled")


async def recover_interrupted_runs(db: Any = None) -> dict[str, int]:
    """把中断的批次/运行收敛为 failed，并同步测试轮次。

    幂等：只匹配未结束的 running/pending 记录。单条批次同步失败只记日志。
    返回 ``{"batches": n, "runs": m, "cycles": k}``。
    """
    if db is None:
        from app.database import AsyncSessionLocal

        if AsyncSessionLocal is None:
            return {"batches": 0, "runs": 0, "cycles": 0}
        async with AsyncSessionLocal() as session:
            return await _recover(session)
    return await _recover(db)


async def _recover(db: Any) -> dict[str, int]:
    now = tz_now()

    # 1) 先收敛运行，批次计数依赖运行状态
    runs = (
        await db.execute(
            select(db_models.TestRun).where(
                db_models.TestRun.status.in_(_ACTIVE_RUN_STATUSES),
                db_models.TestRun.end_time.is_(None),
            )
        )
    ).scalars().all()
    for run in runs:
        run.status = "failed"
        run.failure_kind = run.failure_kind or "unknown"
        run.failure_reason = "服务重启，执行被中断"
        run.end_time = now
        if run.start_time is not None:
            try:
                run.duration = max(
                    0.0, (now - run.start_time).total_seconds()
                )
            except TypeError:  # naive/aware 混用兜底
                run.duration = None
    if runs:
        await db.flush()

    # 2) 收敛批次，并用运行状态回填 passed/failed
    batches = (
        await db.execute(
            select(db_models.RunBatch).where(
                db_models.RunBatch.status == "running",
                db_models.RunBatch.finished_at.is_(None),
            )
        )
    ).scalars().all()
    for batch in batches:
        rows = (
            await db.execute(
                select(db_models.TestRun.status, func.count())
                .where(db_models.TestRun.batch_id == batch.id)
                .group_by(db_models.TestRun.status)
            )
        ).all()
        counts = {str(status): int(count) for status, count in rows}
        batch.passed = counts.get("passed", 0)
        batch.failed = counts.get("failed", 0)
        batch.status = "failed"
        batch.finished_at = now
    if batches:
        await db.commit()

    # 3) 同步测试轮次（sync 内部自行 commit）
    cycles = 0
    for batch in batches:
        if str(getattr(batch, "source", "") or "") != "test_cycle":
            continue
        try:
            from app.services.test_cycle import sync_cycle_from_batch

            await sync_cycle_from_batch(db, batch)
            cycles += 1
        except Exception as exc:  # noqa: BLE001 - 单条轮次同步失败不阻塞启动
            logger.warning(
                "恢复批次 %s 的测试轮次失败: %s", batch.id, exc, exc_info=True
            )

    if runs or batches:
        logger.info(
            "已恢复 %d 个中断批次、%d 条中断运行、%d 个测试轮次",
            len(batches), len(runs), cycles,
        )
    return {"batches": len(batches), "runs": len(runs), "cycles": cycles}


__all__ = ["recover_interrupted_runs"]
