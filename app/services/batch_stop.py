"""098：批次停止最小服务，供报告路由与 Harness 工具共用。"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.crud import run as crud
from app.tz import now as tz_now

logger = logging.getLogger(__name__)


async def _broadcast_batch_cancelled(batch_id: int) -> None:
    try:
        from app.websocket import log_manager

        await log_manager.send_message(
            batch_id,
            {
                "type": "batch_cancelled",
                "timestamp": tz_now().isoformat(),
                "batch_id": batch_id,
                "status": "cancelled",
                "message": "batch cancelled",
            },
        )
    except Exception:  # noqa: BLE001 - WS 广播失败不阻塞停止
        logger.debug("batch control WS broadcast failed", exc_info=True)


async def stop_batch_core(db: AsyncSession, batch) -> dict:
    """停止一个 running/paused 批次：内存信号 + DB 标记 + 在途/待执行 run 取消。"""
    from app import execution_control

    await execution_control.request_stop(batch.id)
    try:
        from app.services.control_store import request_stop as _db_request_stop

        await _db_request_stop(db, batch.id)
    except Exception:  # noqa: BLE001 - 跨进程标记失败不应阻塞本 worker 停止
        logger.warning("写入批次停止标记失败 batch=%s", batch.id, exc_info=True)
    n = await crud.cancel_remaining_batch_runs(
        db, batch.id, message="用户停止执行", include_running=True,
    )
    batch.status = "cancelled"
    batch.finished_at = tz_now()
    await db.commit()
    await _broadcast_batch_cancelled(batch.id)
    return {
        "id": batch.id,
        "status": "cancelled",
        "cancelled_runs": n,
        "message": "已请求停止",
    }
