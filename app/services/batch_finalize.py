"""049/094：批次收尾 —— 等结束 → 幂等认领 → 汇总分类 → 自动重试 → 分级通知。

统一入口是 ``app.services.batch_lifecycle``；本模块保证“收尾恰好一次”：
``run_batches.finalized_at`` 认领成功后才写摘要/调度重试/发通知，重复或并发调用直接跳过。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.config import get_settings
from app.services.failure_triage import decide_notification, summarize_runs
from app.tz import now as tz_now

logger = logging.getLogger(__name__)


async def _claim_finalize(batch_id: int) -> bool:
    """原子认领收尾权；只有把 finalized_at 从 NULL 改成时间的调用者继续执行。"""
    from sqlalchemy import update

    from app import db_models
    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            update(db_models.RunBatch)
            .where(
                db_models.RunBatch.id == batch_id,
                db_models.RunBatch.finalized_at.is_(None),
            )
            .values(finalized_at=tz_now())
        )
        await db.commit()
        return result.rowcount == 1


async def _release_finalize(batch_id: int) -> None:
    """收尾过程抛异常时释放认领标记，允许后续任务重试收尾。"""
    from sqlalchemy import update

    from app import db_models
    from app.database import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(db_models.RunBatch)
                .where(db_models.RunBatch.id == batch_id)
                .values(finalized_at=None)
            )
            await db.commit()
    except Exception:  # noqa: BLE001 - 回滚标记失败只记日志
        logger.warning("批次 %s 收尾标记回滚失败", batch_id, exc_info=True)


async def _finalize_body(batch_id: int, user_id: int | None) -> dict[str, Any] | None:
    from app import db_models
    from app.database import AsyncSessionLocal

    settings = get_settings()

    # 1) 汇总分类并缓存
    async with AsyncSessionLocal() as db:
        from sqlalchemy import select

        batch_row = await db.get(db_models.RunBatch, batch_id)
        if batch_row is None:
            return None
        runs = (
            await db.execute(
                select(db_models.TestRun).where(db_models.TestRun.batch_id == batch_id)
            )
        ).scalars().all()
        summary = summarize_runs(runs)
        batch_name = batch_row.name or f"#{batch_id}"
        is_retry_batch = bool(getattr(batch_row, "auto_retry", False))
        if settings.failure_triage_enabled:
            batch_row.failure_summary = summary
            await db.commit()
        # 1.5) 050：若批次属于测试轮次，回填轮次/计划项状态
        try:
            from app.services.test_cycle import sync_cycle_from_batch

            await sync_cycle_from_batch(db, batch_row)
        except Exception:  # noqa: BLE001 - 回填失败不应影响通知与重试
            logger.warning("批次 %s 轮次回填失败", batch_id, exc_info=True)

    # 2) 环境类失败自动重试（内部幂等）
    retry_info: dict[str, Any] | None = None
    if settings.failure_triage_enabled and summary["kinds"].get("env"):
        try:
            from app.services.failure_retry import maybe_schedule_retry

            retry_info = await maybe_schedule_retry(batch_id, user_id=user_id)
        except Exception:  # noqa: BLE001 - 重试调度失败不应影响通知
            logger.warning("批次 %s 自动重试调度失败", batch_id, exc_info=True)

    # 2.5) 052：定位器失效自愈（清理学习定位器 → 一次受控重跑）
    self_heal_info: dict[str, Any] | None = None
    if getattr(settings, "self_heal_enabled", False) and summary["kinds"].get("locator") and not is_retry_batch:
        try:
            from app.services.self_heal import maybe_self_heal

            self_heal_info = await maybe_self_heal(
                batch_id, summary=summary, user_id=user_id
            )
        except Exception:  # noqa: BLE001 - 自愈失败不影响通知
            logger.warning("批次 %s 定位自愈失败", batch_id, exc_info=True)

    # 3) 按分类决定通知级别（标题沿用「批次「名称」运行完成」的既有口径）
    ntype, _, message = decide_notification(
        summary,
        notify_real_only=settings.failure_notify_real_only,
        triage_enabled=settings.failure_triage_enabled,
        auto_retry_enabled=settings.failure_auto_retry_enabled,
        retry_batch_id=(retry_info or {}).get("batch_id"),
        retried_cases=int((retry_info or {}).get("cases") or 0),
        is_retry_batch=is_retry_batch,
    )
    title = f"批次「{batch_name}」运行完成"

    webhook_info: dict[str, Any] | None = None
    if user_id:
        try:
            async with AsyncSessionLocal() as db:
                db.add(
                    db_models.Notification(
                        user_id=user_id,
                        type=ntype,
                        title=title,
                        message=message,
                        batch_id=batch_id,
                    )
                )
                await db.commit()
                # 082：复用同一 session 做 Webhook 推送，避免额外连接
                try:
                    from app.services.webhooks import dispatch_batch_webhooks

                    _batch = await db.get(db_models.RunBatch, batch_id)
                    if _batch is not None:
                        webhook_info = await dispatch_batch_webhooks(db, _batch)
                except Exception:  # noqa: BLE001 - 外发失败不影响批次
                    logger.warning("批次 %s Webhook 推送失败", batch_id, exc_info=True)
        except Exception:  # noqa: BLE001 - 通知失败不影响执行
            logger.warning("批次 %s 通知创建失败", batch_id, exc_info=True)

    return {
        "summary": summary,
        "webhooks": webhook_info,
        "retry": retry_info,
        "self_heal": self_heal_info,
        "notification": (ntype, title, message),
    }


async def finalize_batch(
    batch_id: int,
    user_id: int | None,
    *,
    max_wait_seconds: int = 7200,
    poll_interval: float = 2.0,
) -> dict[str, Any] | None:
    """收尾一个批次：等待结束 → 幂等认领 → 写摘要/调度重试/通知；重复调用返回 None。"""
    from app import db_models
    from app.database import AsyncSessionLocal

    deadline = time.monotonic() + max_wait_seconds
    batch = None
    while time.monotonic() < deadline:
        async with AsyncSessionLocal() as db:
            batch = await db.get(db_models.RunBatch, batch_id)
            if batch is None:
                return None
            # 暂停中的批次仍在执行（只是停在检查点），不能提前收尾；
            # 必须等到真正结束（finished_at）或取消/失败等终态。
            if batch.finished_at is not None or str(batch.status or "") not in (
                "running", "pending", "paused",
            ):
                break
        batch = None
        await asyncio.sleep(poll_interval)
    if batch is None:
        logger.warning("批次 %s 在 %ss 内未完成，跳过收尾", batch_id, max_wait_seconds)
        return None

    if not await _claim_finalize(batch_id):
        logger.info("批次 %s 已收尾，跳过重复收尾", batch_id)
        return None
    try:
        return await _finalize_body(batch_id, user_id)
    except BaseException:
        await _release_finalize(batch_id)
        raise


__all__ = ["finalize_batch"]
