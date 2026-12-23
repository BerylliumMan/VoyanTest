"""067：独立 executor 进程入口。

用法::

    python -m app.worker

该进程不监听 HTTP，只做三件事：心跳、启动恢复、消费数据库队列。通过
``QUEUE_CONSUMER=true`` 与 API 进程（``QUEUE_CONSUMER=false``）配合实现真实
多进程执行；多个 worker 可同时启动，由 ``FOR UPDATE SKIP LOCKED`` 抢任务。
"""

from __future__ import annotations

import asyncio
import logging
import signal

from app.config import get_settings
from app.services.queue_worker import start_queue_worker, stop_queue_worker
from app.services.worker_registry import (
    start_worker_heartbeat,
    stop_worker_heartbeat,
)

logger = logging.getLogger(__name__)


async def run() -> None:
    settings = get_settings()
    if not getattr(settings, "queue_enabled", False):
        logger.warning("QUEUE_ENABLED 未开启，worker 仍会启动等待（避免空转）")

    stop_event = asyncio.Event()

    def _stop(*_args):
        stop_event.set()

    try:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, _stop)
            except NotImplementedError:  # pragma: no cover - Windows
                pass
    except Exception:  # noqa: BLE001
        pass

    from app.database import init_db_engine

    if not await init_db_engine(retries=10, retry_delay_sec=2.0):
        logger.error("executor 数据库初始化失败，退出")
        return

    await start_worker_heartbeat()
    try:
        from app.services.recovery import recover_interrupted_runs

        try:
            stats = await recover_interrupted_runs()
            logger.info("executor 启动恢复: %s", stats)
        except Exception:  # noqa: BLE001 - 恢复失败不阻塞消费
            logger.warning("executor 启动恢复失败", exc_info=True)
        try:
            from core.agent_harness.team import recover_team_sessions

            _teams = await recover_team_sessions()
            if _teams:
                logger.info("executor Harness 协作恢复: %s", _teams)
        except Exception:  # noqa: BLE001
            logger.warning("executor Harness 协作恢复失败", exc_info=True)
        await start_queue_worker()
        logger.info("executor 进程已启动")
        await stop_event.wait()
    finally:
        logger.info("executor 进程退出中")
        await stop_queue_worker()
        await stop_worker_heartbeat(mark_dead=True)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(run())


if __name__ == "__main__":  # pragma: no cover
    main()
