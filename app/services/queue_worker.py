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
    await run_batch_test_cases(
        [int(c) for c in payload.get("case_ids") or []],
        int(payload["project_id"]),
        batch_id=batch_id,
        environment_id=payload.get("environment_id"),
        api_concurrency=payload.get("concurrency"),
        ui_workers=payload.get("ui_workers"),
        triggered_by=payload.get("triggered_by"),
    )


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
    interval = 1.0
    while True:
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
