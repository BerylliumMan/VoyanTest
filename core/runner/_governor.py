"""059：跨批次 API 并发治理（全局上限 + 项目上限）。

同一事件循环内共享一个 governor；任务按「项目 → 全局」顺序获取许可，
避免不同项目互相挤占，也避免单个项目占满全局并发。
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator

_GOVERNORS: dict[tuple[int, int], "ApiGovernor"] = {}


class ApiGovernor:
    def __init__(self, global_limit: int, default_project_limit: int) -> None:
        self.global_limit = max(1, min(64, int(global_limit)))
        self.default_project_limit = max(1, min(64, int(default_project_limit)))
        self._global = asyncio.Semaphore(self.global_limit)
        self._projects: dict[int, asyncio.Semaphore] = {}
        self.in_flight = 0
        self.max_in_flight = 0

    def project_semaphore(self, project_id: int, limit: int | None) -> asyncio.Semaphore:
        key = int(project_id or 0)
        sem = self._projects.get(key)
        if sem is None:
            sem = asyncio.Semaphore(max(1, min(64, int(limit or self.default_project_limit))))
            self._projects[key] = sem
        return sem

    @asynccontextmanager
    async def slot(self, project_id: int, project_limit: int | None = None) -> AsyncIterator[None]:
        sem = self.project_semaphore(project_id, project_limit)
        await sem.acquire()
        acquired_global = False
        try:
            await self._global.acquire()
            acquired_global = True
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            try:
                yield
            finally:
                self.in_flight -= 1
        finally:
            if acquired_global:
                self._global.release()
            sem.release()


def get_api_governor(global_limit: int, default_project_limit: int) -> ApiGovernor:
    loop = asyncio.get_running_loop()
    key = (id(loop), max(1, int(global_limit)))
    gov = _GOVERNORS.get(key)
    if gov is None:
        gov = ApiGovernor(global_limit, default_project_limit)
        _GOVERNORS[key] = gov
    return gov
