"""059：全局/项目并发治理与分片负载均衡。"""
from __future__ import annotations

import asyncio

import pytest

from app.routers.testcase.execution._client import _split_shards
from core.runner._governor import ApiGovernor


@pytest.mark.asyncio
async def test_governor_enforces_global_limit():
    gov = ApiGovernor(global_limit=2, default_project_limit=4)
    active = 0
    peak = 0

    async def task():
        nonlocal active, peak
        async with gov.slot(project_id=1):
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.02)
            active -= 1

    await asyncio.gather(*(task() for _ in range(6)))
    assert peak == 2


@pytest.mark.asyncio
async def test_governor_enforces_project_limit():
    gov = ApiGovernor(global_limit=8, default_project_limit=4)
    active = {1: 0, 2: 0}
    peak = {1: 0, 2: 0}

    async def task(pid: int):
        async with gov.slot(project_id=pid, project_limit=1):
            active[pid] += 1
            peak[pid] = max(peak[pid], active[pid])
            await asyncio.sleep(0.02)
            active[pid] -= 1

    await asyncio.gather(*(task(1) for _ in range(3)), *(task(2) for _ in range(3)))
    assert peak[1] == 1 and peak[2] == 1


def test_split_shards_balances_by_duration():
    items = [{"id": i} for i in range(1, 5)]
    durations = {1: 10.0, 2: 8.0, 3: 1.0, 4: 1.0}
    chunks = _split_shards(items, ["a", "b"], durations)
    assert len(chunks) == 2
    loads = []
    for _, chunk in chunks:
        loads.append(sum(durations[item["id"]] for item in chunk))
    assert abs(loads[0] - loads[1]) <= 1.0
    # 两个长用例必须落在不同分片
    assert {chunk[0]["id"] for _, chunk in chunks} == {1, 2}
    # 片内保持原顺序
    for _, chunk in chunks:
        ids = [item["id"] for item in chunk]
        assert ids == sorted(ids)


def test_split_shards_contiguous_without_durations():
    items = [{"id": i} for i in range(1, 6)]
    chunks = _split_shards(items, ["a", "b"])
    assert [len(c[1]) for c in chunks] == [3, 2]
