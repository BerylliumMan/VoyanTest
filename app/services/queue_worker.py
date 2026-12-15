"""062：消费数据库队列的 executor worker 循环。"""

from __future__ import annotations

import asyncio
import logging

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.services import job_queue
from app.services.worker_registry import WORKER_ID

logger = logging.getLogger(__name__)

_task: asyncio.Task | None = None


async def _handle_batch(db, payload: dict) -> None:
    from core.runner._orchestrator import run_batch_test_cases

    batch_id = int(payload["batch_id"])
    # 接管批次归属，后续恢复按本 worker 心跳判断
    from app import db_models
    from sqlalchemy import update

    await db.execute(
        update(db_models.RunBatch)
        .where(db_models.RunBatch.id == batch_id)
        .values(owner_worker_id=WORKER_ID)
    )
    await db.commit()
    user_id = payload.get("user_id")
    storage_state = None
    _ssid = payload.get("storage_state_id")
    if _ssid is not None:
        from app.models.storage_state import StorageState

        _ss = await db.get(StorageState, int(_ssid))
        storage_state = _ss.data if _ss is not None else None
    try:
        await run_batch_test_cases(
            [int(c) for c in payload.get("case_ids") or []],
            int(payload["project_id"]),
            batch_id=batch_id,
            environment_id=payload.get("environment_id"),
            api_concurrency=payload.get("concurrency"),
            ui_workers=payload.get("ui_workers"),
            triggered_by=payload.get("triggered_by"),
            owner_id=user_id,
            extra_variables=payload.get("extra_variables"),
            url_rewrites=payload.get("url_rewrites"),
            network_profile=payload.get("network_profile"),
            storage_state=storage_state,
            browser_override=payload.get("browser"),
            device_profile=payload.get("device_profile"),
        )
    except Exception:
        # 执行链审计：worker 进程仍存活时，启动/周期恢复会因 owner 心跳正常而
        # 跳过该批次；必须显式收敛，否则批次永久停在 running。
        logger.exception("排队批次执行异常 batch=%s", batch_id)
        try:
            from app.database import AsyncSessionLocal
            from app.services.recovery import recover_interrupted_runs as _recover

            async with AsyncSessionLocal() as rdb:
                await _recover(rdb, force_batch_ids={batch_id})
        except Exception:  # noqa: BLE001 - 收敛失败仍继续收尾/上抛
            logger.warning("排队批次异常收敛失败 batch=%s", batch_id, exc_info=True)
        try:
            from app.services.batch_finalize import finalize_batch as _fin

            await _fin(batch_id, user_id)
        except Exception:  # noqa: BLE001
            logger.warning("排队批次异常收尾失败 batch=%s", batch_id, exc_info=True)
        raise
    # 067：排队批次由 worker 收尾（环境重试/自愈/通知），API 进程不再持有任务
    from app.services.batch_finalize import finalize_batch

    try:
        await finalize_batch(batch_id, user_id)
    except Exception:  # noqa: BLE001 - 收尾失败不能把已完成的批次标成失败
        logger.warning("排队批次收尾失败 batch=%s", batch_id, exc_info=True)


async def _handle_generate(db, payload: dict) -> dict:
    from app.services.api_code_cases import bulk_generate_cases

    result = await bulk_generate_cases(
        db,
        project_id=int(payload["project_id"]),
        mode=payload.get("mode") or "missing",
        max_definitions=payload.get("max_definitions"),
        max_each=payload.get("max_each"),
        dry_run=False,
        engine=payload.get("engine") or "rules",
        auto_source="queue",
    )
    await db.commit()
    return result


async def _loop() -> None:
    from app.config import get_settings as _get_settings

    settings = _get_settings()
    interval = float(getattr(settings, "queue_poll_interval_sec", 1.0) or 1.0)
    reclaim_interval = int(getattr(settings, "queue_reclaim_interval_sec", 20) or 0)
    ticks = 0
    while True:
        ticks += 1
        if reclaim_interval > 0 and ticks % max(1, int(reclaim_interval / max(interval, 0.1))) == 0:
            try:
                async with AsyncSessionLocal() as rdb:
                    n = await job_queue.reclaim_stale(rdb, worker_id=WORKER_ID)
                    try:
                        from app.services.recovery import recover_interrupted_runs

                        stats = await recover_interrupted_runs(db=rdb)
                        if stats.get("batches") or stats.get("runs"):
                            logger.warning("回收失联 worker 批次: %s", stats)
                    except Exception:  # noqa: BLE001
                        logger.warning("周期恢复失败", exc_info=True)
                if n:
                    logger.warning("回收失联 worker 任务 %s 个", n)
            except Exception:  # noqa: BLE001 - 回收失败不阻塞消费
                logger.warning("队列任务回收失败", exc_info=True)
        job = None
        db = None
        try:
            db = AsyncSessionLocal()
            job = await job_queue.claim_next(db, WORKER_ID)
            if job is None:
                await db.close()
                await asyncio.sleep(interval)
                continue
            result = None
            if job.kind == "batch":
                await _handle_batch(db, job.payload or {})
            elif job.kind == "api_bulk_generate":
                result = await _handle_generate(db, job.payload or {})
            else:
                raise ValueError(f"未知任务类型: {job.kind}")
            await job_queue.complete(db, job.id, result)
            logger.info("队列任务完成 job=%s kind=%s", job.id, job.kind)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 任务失败写回队列，循环继续
            logger.exception("队列任务执行失败 job=%s", getattr(job, "id", None))
            if job is not None and db is not None:
                # 会话可能已被执行异常污染，先回滚再写失败状态
                try:
                    await db.rollback()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    await job_queue.fail(db, job.id, str(exc))
                except Exception:  # noqa: BLE001
                    logger.warning("队列任务失败状态写回失败", exc_info=True)
        finally:
            if db is not None:
                try:
                    await db.close()
                except Exception:  # noqa: BLE001
                    pass
        await asyncio.sleep(interval)


async def start_queue_worker() -> None:
    global _task
    if not getattr(get_settings(), "queue_enabled", False):
        return
    if not getattr(get_settings(), "queue_consumer_enabled", True):
        logger.info("队列消费在本进程关闭（独立 executor 模式）")
        return
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop(), name="queue-worker")
        logger.info("数据库队列 worker 已启动")


async def stop_queue_worker() -> None:
    global _task
    task = _task
    _task = None
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
