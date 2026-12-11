"""090：advisory 锁连接使用 AUTOCOMMIT，避免 idle in transaction。"""
from __future__ import annotations

import pytest

from app import database as db_mod
from app.scheduler import TaskScheduler
from core.browser_pool import BrowserPool


class _FakeConn:
    def __init__(self, events: list):
        self.events = events

    async def execution_options(self, **kwargs):
        self.events.append(("options", kwargs))
        return self

    async def scalar(self, *args, **kwargs):
        self.events.append("scalar")
        return True

    async def close(self):
        self.events.append("close")


class _FakeEngine:
    class dialect:  # noqa: N801 - 模拟 Dialect
        name = "postgresql"

    def __init__(self, events: list):
        self.events = events
        self.conn = _FakeConn(events)

    async def connect(self):
        self.events.append("connect")
        return self.conn


@pytest.mark.asyncio
async def test_browser_pool_advisory_uses_autocommit(monkeypatch):
    events: list = []
    fake = _FakeEngine(events)
    monkeypatch.setattr(db_mod, "engine", fake)

    conn = await BrowserPool._acquire_pg_lock(47, 1)
    assert conn is fake.conn
    assert events[0] == "connect"
    assert events[1] == ("options", {"isolation_level": "AUTOCOMMIT"})
    assert events[2] == "scalar"
    await conn.close()


@pytest.mark.asyncio
async def test_scheduler_leader_uses_autocommit(monkeypatch):
    events: list = []
    fake = _FakeEngine(events)
    monkeypatch.setattr(db_mod, "engine", fake)

    sched = TaskScheduler()
    assert await sched._acquire_leader() is True
    assert events[0] == "connect"
    assert events[1] == ("options", {"isolation_level": "AUTOCOMMIT"})
    assert events[2] == "scalar"
    assert sched._leader_conn is fake.conn
    sched._release_leader = lambda: None  # 避免创建关闭任务
