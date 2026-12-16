"""094：统一批次生命周期入口。

约定：所有批次执行入口都通过这里启动任务，由这里保证「结束后恰好收尾一次」：

- 正常完成 / 取消 / 失败：``finalize_batch`` 等待批次终态 → 幂等认领 → 摘要/重试/自愈/通知
- 执行任务抛异常：先按 recovery 收敛该批次（避免永久 running），再收尾，最后把异常上抛/记日志
- 重复收尾（定时恢复、外层 finally、重试任务等）由 ``run_batches.finalized_at`` 兜底，不会重复通知或重试

两种启动方式：
- ``spawn_batch_task(batch_id, coro, user_id=...)``：HTTP/后台入口用，返回 Task，异常记日志
- ``await run_batch_and_finalize(batch_id, coro, user_id=...)``：测试或需要等待完成时用
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from typing import Any

logger = logging.getLogger(__name__)

# 防止后台 Task 被 GC（强引用集合；与 093 前 execution._server 的约束一致）
_BG_TASKS: set[asyncio.Task] = set()


async def _converge_failed_batch(batch_id: int) -> None:
    from app.database import AsyncSessionLocal
    from app.services.recovery import recover_interrupted_runs

    async with AsyncSessionLocal() as db:
        await recover_interrupted_runs(db, force_batch_ids={int(batch_id)})


async def run_batch_and_finalize(
    batch_id: int,
    coro: Awaitable[Any],
    *,
    user_id: int | None,
    max_wait_seconds: int = 7200,
) -> Any:
    """等待执行任务结束并收尾；任务异常时收敛批次后上抛。

    取消语义（094 修复）：任务被取消时不再进入收尾等待。此前的实现里，若取消恰好
    落在「异常收敛」await 上，``finally`` 会再次 ``await finalize_batch(...)`` 开始
    一轮新的 2 小时轮询，且不会再收到取消信号，导致进程/测试关停被挂住。
    """
    cancelled = False
    try:
        return await coro
    except asyncio.CancelledError:
        cancelled = True
        raise
    except Exception:
        logger.exception("批次 %s 执行任务异常，按中断收敛", batch_id)
        try:
            await _converge_failed_batch(batch_id)
        except asyncio.CancelledError:
            cancelled = True
            raise
        except Exception:  # noqa: BLE001 - 收敛失败不掩盖原始异常
            logger.warning("批次 %s 异常收敛失败", batch_id, exc_info=True)
        raise
    finally:
        if not cancelled:
            try:
                from app.services.batch_finalize import finalize_batch

                await finalize_batch(batch_id, user_id, max_wait_seconds=max_wait_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - 收尾失败不能覆盖执行结果
                logger.warning("批次 %s 收尾失败", batch_id, exc_info=True)


def spawn_batch_task(
    batch_id: int,
    coro: Awaitable[Any],
    *,
    user_id: int | None,
    max_wait_seconds: int = 7200,
) -> asyncio.Task:
    """后台启动批次执行 + 收尾；使用方无需再在 finally 里 notify/finalize。"""
    task = asyncio.create_task(
        run_batch_and_finalize(
            batch_id, coro, user_id=user_id, max_wait_seconds=max_wait_seconds
        )
    )
    _BG_TASKS.add(task)

    def _on_done(t: asyncio.Task) -> None:
        _BG_TASKS.discard(t)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.error(
                "批次后台任务失败 batch=%s",
                batch_id,
                exc_info=(type(exc), exc, exc.__traceback__),
            )

    task.add_done_callback(_on_done)
    return task


__all__ = ["run_batch_and_finalize", "spawn_batch_task"]
