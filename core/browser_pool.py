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
    @asynccontextmanager
    async def project_lock(
        cls, project_id: int, owner_id: int | None = None
    ) -> AsyncIterator[None]:
        """Serialize browser work for one (project, owner)."""
        lock = await cls._get_project_lock(project_id, owner_id)
        async with lock:
            yield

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
        except Exception as exc:
            async with cls._lock:
                cls._creating.pop(key, None)
                if not fut.done():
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
