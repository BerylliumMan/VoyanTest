"""051：并发调度器单测（纯 asyncio，无 DB/网络）。"""

from __future__ import annotations

import asyncio

import pytest

from core.runner._parallel import run_parallel_ordered

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_concurrency_cap_and_order():
    active = 0
    peak = 0

    async def fn(i: int) -> int:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01 * (i % 3))
        active -= 1
        return i * 2

    results = await run_parallel_ordered(list(range(9)), fn, concurrency=3)
    assert results == [i * 2 for i in range(9)]
    assert peak <= 3
    assert peak >= 2  # 不能退化成串行


@pytest.mark.asyncio
async def test_exception_isolated():
    async def fn(i: int) -> int:
        if i == 2:
            raise RuntimeError("boom")
        await asyncio.sleep(0)
        return i

    results = await run_parallel_ordered([0, 1, 2, 3], fn, concurrency=2)
    assert results == [0, 1, None, 3]


@pytest.mark.asyncio
async def test_abort_skips_pending():
    started: list[int] = []
    abort = asyncio.Event()

    async def fn(i: int) -> int:
        started.append(i)
        if i == 0:
            await asyncio.sleep(0.01)
            abort.set()
        await asyncio.sleep(0.01)
        return i

    results = await run_parallel_ordered(
        list(range(6)), fn, concurrency=1, abort_event=abort
    )
    assert results[0] == 0
    assert all(r is None for r in results[1:])
    assert started == [0]


@pytest.mark.asyncio
async def test_concurrency_one_is_serial():
    active = 0
    peak = 0

    async def fn(i: int) -> int:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        return i

    results = await run_parallel_ordered([1, 2, 3], fn, concurrency=1)
    assert results == [1, 2, 3]
    assert peak == 1
