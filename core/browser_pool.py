"""
Browser pool — lightweight singleton managing shared PlaywrightMCPManager per
``(project_id, owner_id)``.

061：浏览器实例与执行锁按用户隔离。同一项目的不同用户各自拥有浏览器，
可并行执行 UI 用例；同一用户在同一项目内仍串行，避免同一浏览器上的
页面/导航互相干扰。

``owner_id`` 缺省为 0，供内部调用、录制池和旧调用方保持兼容。
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator, Awaitable, Callable, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

PoolKey = tuple[int, int]


class BrowserPool:
    """Singleton that tracks active PlaywrightMCPManager per (project, owner)."""

    _instances: dict[PoolKey, object] = {}
    _lock: asyncio.Lock = asyncio.Lock()
    _project_locks: dict[PoolKey, asyncio.Lock] = {}
    _creating: dict[PoolKey, asyncio.Future] = {}
    _last_used: dict[PoolKey, float] = {}

    @staticmethod
    def _key(project_id: int, owner_id: int | None = None) -> PoolKey:
        return (int(project_id), int(owner_id or 0))

    @classmethod
    async def _get_project_lock(
        cls, project_id: int, owner_id: int | None = None
    ) -> asyncio.Lock:
        key = cls._key(project_id, owner_id)
        async with cls._lock:
            lock = cls._project_locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                cls._project_locks[key] = lock
            return lock

    @classmethod
    async def _acquire_pg_lock(cls, project_id: int, owner_id: int | None):
        """062：跨进程串行同一 (project, owner) 的浏览器工作。

        PostgreSQL advisory lock 依赖连接存活；worker 崩溃时连接断开自动释放。
        SQLite/测试环境返回 None，只保留进程内锁。
        """
        from app import database as db_mod

        engine = getattr(db_mod, "engine", None)
        if engine is None or engine.dialect.name != "postgresql":
            return None
        from sqlalchemy import text

        key = f"browser:{int(project_id)}:{int(owner_id or 0)}"
        conn = await engine.connect()
        # 090：advisory lock 为会话级锁，无需事务；AUTOCOMMIT 避免批次执行期间
        # 该连接一直处于 idle in transaction。
        try:
            await conn.execution_options(isolation_level="AUTOCOMMIT")
        except Exception:  # noqa: BLE001
            logger.debug("设置浏览器 advisory 连接 AUTOCOMMIT 失败", exc_info=True)
        while True:
            got = await conn.scalar(
                text("SELECT pg_try_advisory_lock(hashtext(:k))"), {"k": key}
            )
            if got:
                return conn
            await asyncio.sleep(0.5)

    @classmethod
    @asynccontextmanager
    async def project_lock(
        cls, project_id: int, owner_id: int | None = None
    ) -> AsyncIterator[None]:
        """Serialize browser work for one (project, owner)."""
        lock = await cls._get_project_lock(project_id, owner_id)
        async with lock:
            conn = await cls._acquire_pg_lock(project_id, owner_id)
            try:
                yield
            finally:
                if conn is not None:
                    try:
                        from sqlalchemy import text

                        await conn.scalar(
                            text("SELECT pg_advisory_unlock(hashtext(:k))"),
                            {"k": f"browser:{int(project_id)}:{int(owner_id or 0)}"},
                        )
                    except Exception:  # noqa: BLE001 - 连接已断时锁已自动释放
                        logger.debug("释放浏览器 advisory lock 失败", exc_info=True)
                    finally:
                        await conn.close()

    @classmethod
    async def run_exclusive(
        cls,
        project_id: int,
        coro_factory: Callable[[], Awaitable[T]],
        owner_id: int | None = None,
    ) -> T:
        async with cls.project_lock(project_id, owner_id):
            return await coro_factory()

    @classmethod
    async def get_or_create(
        cls, project_id: int, factory, owner_id: int | None = None
    ) -> object:
        """Return the active manager for a key, creating at most one."""
        key = cls._key(project_id, owner_id)
        async with cls._lock:
            stale = cls._instances.get(key)
        if stale is not None:
            alive = await stale.ping() if hasattr(stale, "ping") else True
            if alive:
                cls._last_used[key] = time.time()
                logger.info(
                    "Reusing existing browser for project=%s owner=%s",
                    project_id, owner_id or 0,
                )
                return stale
            logger.warning(
                "Dropping unresponsive browser for project=%s owner=%s",
                project_id, owner_id or 0,
            )
            await cls.close(project_id, owner_id)

        async with cls._lock:
            if key in cls._instances:
                return cls._instances[key]
            fut = cls._creating.get(key)
            if fut is not None:
                creating = False
            else:
                fut = asyncio.get_running_loop().create_future()
                cls._creating[key] = fut
                creating = True

        if not creating:
            return await fut

        try:
            logger.info(
                "Creating new browser for project=%s owner=%s",
                project_id, owner_id or 0,
            )
            mgr = await factory()
            async with cls._lock:
                cls._instances[key] = mgr
                cls._creating.pop(key, None)
                cls._last_used[key] = time.time()
                if not fut.done():
                    fut.set_result(mgr)
            return mgr
        except BaseException as exc:
            # 093：创建任务被取消（CancelledError/BaseException）时也必须清理 _creating，
            # 否则后续同 key 请求会 await 一个永不完成的 future 而永久挂起
            async with cls._lock:
                cls._creating.pop(key, None)
                if not fut.done():
                    if isinstance(exc, asyncio.CancelledError):
                        fut.cancel()
                    else:
                        fut.set_exception(exc)
            raise

    @classmethod
    async def register(
        cls, project_id: int, manager, owner_id: int | None = None
    ) -> None:
        key = cls._key(project_id, owner_id)
        async with cls._lock:
            cls._instances[key] = manager
            cls._last_used[key] = time.time()

    @classmethod
    async def is_active(
        cls, project_id: int, owner_id: int | None = None
    ) -> bool:
        async with cls._lock:
            return cls._key(project_id, owner_id) in cls._instances

    @classmethod
    async def get(cls, project_id: int, owner_id: int | None = None):
        key = cls._key(project_id, owner_id)
        async with cls._lock:
            mgr = cls._instances.get(key)
            if mgr is not None:
                cls._last_used[key] = time.time()
            return mgr

    @classmethod
    async def close(cls, project_id: int, owner_id: int | None = None) -> None:
        key = cls._key(project_id, owner_id)
        async with cls._lock:
            mgr = cls._instances.pop(key, None)
            cls._last_used.pop(key, None)
        if mgr is None:
            logger.warning(
                "BrowserPool.close(%s,%s): no active manager", project_id, owner_id or 0
            )
            return
        try:
            await mgr.stop()
            logger.info(
                "Browser for project=%s owner=%s stopped", project_id, owner_id or 0
            )
        except Exception:  # noqa: BLE001
            logger.warning(
                "Browser for project=%s owner=%s failed to stop cleanly",
                project_id, owner_id or 0, exc_info=True,
            )

    @classmethod
    async def sweep_idle(cls, timeout_sec: float) -> int:
        """Close managers idle longer than *timeout_sec*; return count."""
        if timeout_sec <= 0:
            return 0
        now = time.time()
        async with cls._lock:
            stale = [
                key for key, ts in cls._last_used.items()
                if now - ts >= timeout_sec and key in cls._instances
            ]
        for key in stale:
            await cls.close(key[0], key[1])
        return len(stale)


browser_pool = BrowserPool
