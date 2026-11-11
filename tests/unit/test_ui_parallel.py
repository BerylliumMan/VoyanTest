"""051 Phase 4：UI 多 worker 并发辅助（不启浏览器 / 不连数据库）。"""

from __future__ import annotations

import asyncio
import time

import pytest

from core.runner._parallel import run_ui_batch_parallel


class _FakeDB:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, *args, **kwargs):
        return None

    async def commit(self):
        return None


@pytest.fixture(autouse=True)
def _patch_env(monkeypatch):
    import app.database as db_mod
    import app.execution_control as ec
    import app.crud.run as crud_run

    monkeypatch.setattr(db_mod, "AsyncSessionLocal", lambda: _FakeDB())

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(ec, "wait_if_paused", _noop)
    monkeypatch.setattr(ec, "is_stopped", lambda batch_id: False)
    monkeypatch.setattr(crud_run, "cancel_remaining_batch_runs", _noop)
    yield


def _runs(n: int):
    return [(100 + i, 200 + i, False, None, None) for i in range(n)]


@pytest.mark.asyncio
async def test_ui_workers_run_concurrently_and_keep_order():
    starts: list[tuple[int, float]] = []
    ends: list[tuple[int, float]] = []

    async def _exec(entry, db, manager):
        starts.append((entry[0], time.monotonic()))
        await asyncio.sleep(0.06)
        ends.append((entry[0], time.monotonic()))
        return {"case_id": entry[0], "status": "passed", "batch_id": 9}

    results = await run_ui_batch_parallel(
        _runs(2), batch_id=9, workers=2,
        managers=[object(), object()], execute=_exec,
        mark_failed=_fail_unused,
    )
    assert [r["case_id"] for r in results] == [100, 101]
    # 两个用例的区间必须重叠（并发的充分条件）
    assert max(s for _, s in starts) < min(e for _, e in ends)


@pytest.mark.asyncio
async def test_stop_on_error_aborts_unstarted():
    calls: list[int] = []
    marks: list[tuple[int, str]] = []

    async def _exec(entry, db, manager):
        calls.append(entry[0])
        return {"case_id": entry[0], "status": "failed", "batch_id": 9}

    async def _mark(db, run_id, message, **kwargs):
        marks.append((run_id, message))

    results = await run_ui_batch_parallel(
        _runs(3), batch_id=9, workers=1,
        managers=[object()], execute=_exec, mark_failed=_mark,
        stop_on_error=True,
    )
    assert calls == [100]  # 串行：首个失败后不再启动后续用例
    assert len(marks) >= 2  # 101/102 被标记为前序失败停止
    assert all("stop_on_error" in m or "前序" in m for _, m in marks)
    assert len(results) == 3


async def _fail_unused(*args, **kwargs):
    raise AssertionError("不应触发失败落库")
