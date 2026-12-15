"""启动恢复：收敛服务重启后遗留的批次/运行状态（056 P0）。

后台执行任务只存在于进程内，服务重启会直接丢失。若不处理，
run_batches 会永久停留在 running，test_runs 停留在 pending/running，
报告与测试计划轮次都无法结束。

062：多 worker 下只接管 owner 心跳已过期的批次；同主机已退出进程的心跳
会在启动时立即标死，因此单机重启仍能马上恢复。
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


async def recover_interrupted_runs(
    db: Any = None, *, force_batch_ids: set[int] | None = None
) -> dict[str, int]:
    """把中断的批次/运行收敛为 failed，并同步测试轮次。

    幂等：只匹配未结束的 running/pending 记录。单条批次同步失败只记日志。
    返回 ``{"batches": n, "runs": m, "cycles": k}``。
    """
    if db is None:
        from app.database import AsyncSessionLocal

        if AsyncSessionLocal is None:
            return {"batches": 0, "runs": 0, "cycles": 0}
        async with AsyncSessionLocal() as session:
            return await _recover(session, force_batch_ids=force_batch_ids)
    return await _recover(db, force_batch_ids=force_batch_ids)


async def _recover(db: Any, *, force_batch_ids: set[int] | None = None) -> dict[str, int]:
    now = tz_now()
    from app.services.worker_registry import cleanup_dead_local_workers, is_worker_alive

    await cleanup_dead_local_workers(db)

    # 0) 先确定可接管的批次：owner 为空或心跳已过期
    active_batches = (
        await db.execute(
            select(db_models.RunBatch).where(
                db_models.RunBatch.status.in_(("running", "paused")),
                db_models.RunBatch.finished_at.is_(None),
            )
        )
    ).scalars().all()
    from app.config import get_settings

    grace_sec = max(0, int(getattr(get_settings(), "recovery_grace_sec", 60) or 0))
    recoverable = []
    for batch in active_batches:
        owner = getattr(batch, "owner_worker_id", None)
        if force_batch_ids and batch.id in force_batch_ids:
            recoverable.append(batch)
            continue
        if owner and await is_worker_alive(db, owner):
            continue
        # 093：无 owner 的批次可能刚被创建/正在登记 owner，给一个宽限期再回收
        if not owner and grace_sec:
            created = getattr(batch, "created_at", None)
            if created is not None:
                try:
                    if (now - created).total_seconds() < grace_sec:
                        continue
                except TypeError:
                    pass
        recoverable.append(batch)
    recoverable_ids = {b.id for b in recoverable}

    # 1) 收敛运行；仅接管可恢复批次下的运行（或没有批次的孤儿运行）
    runs = (
        await db.execute(
            select(db_models.TestRun).where(
                db_models.TestRun.status.in_(_ACTIVE_RUN_STATUSES),
                db_models.TestRun.end_time.is_(None),
            )
        )
    ).scalars().all()
    runs = [
        r for r in runs
        if r.batch_id in recoverable_ids
        or (r.batch_id is None and not getattr(r, "owner_worker_id", None))
        or (r.batch_id is None and not await is_worker_alive(db, getattr(r, "owner_worker_id", None)))
    ]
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
    batches = recoverable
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
    if runs or batches:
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
