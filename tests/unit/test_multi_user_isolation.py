"""061：多用户隔离单测（浏览器池 / 录制 / 生成归属与配额）。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from core.browser_pool import BrowserPool


class _FakeManager:
    def __init__(self, name="m"):
        self.name = name
        self.cdp_url = f"http://127.0.0.1/{name}"
        self.stopped = False
        self.started = False

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True

    async def ping(self):
        return True


@pytest.mark.asyncio
async def test_browser_pool_isolates_owners_and_locks():
    BrowserPool._instances.clear()
    BrowserPool._project_locks.clear()
    BrowserPool._creating.clear()
    BrowserPool._last_used.clear()

    async def factory1():
        return _FakeManager("u1")

    async def factory2():
        return _FakeManager("u2")

    m1 = await BrowserPool.get_or_create(47, factory1, owner_id=1)
    m2 = await BrowserPool.get_or_create(47, factory2, owner_id=2)
    assert m1 is not m2
    assert m1.name == "u1" and m2.name == "u2"

    async with BrowserPool.project_lock(47, 1):
        # 同一 owner 被串行
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(BrowserPool.project_lock(47, 1).__aenter__(), 0.05)

    # 不同 owner 不互相阻塞
    async with BrowserPool.project_lock(47, 2):
        pass

    await BrowserPool.close(47, 1)
    await BrowserPool.close(47, 2)
    assert not await BrowserPool.is_active(47, 1)
    assert not await BrowserPool.is_active(47, 2)


@pytest.mark.asyncio
async def test_recording_manager_per_user(monkeypatch):
    import app.routers.recordings as rec

    class FakeMgr(_FakeManager):
        def __init__(self, **kwargs):
            super().__init__("rec")

    monkeypatch.setattr(rec, "PlaywrightMCPManager", FakeMgr)
    rec._recording_managers.clear()
    rec._recording_tasks.clear()
    rec._recording_ready.clear()

    m1 = await rec._get_recording_manager(1)
    m2 = await rec._get_recording_manager(2)
    assert m1 is not None and m2 is not None
    assert m1 is not m2

    await rec.shutdown_recording_managers()
    assert m1.stopped and m2.stopped


@pytest.mark.asyncio
async def test_gen_slots_per_user_and_global():
    from app.routers.gen import state

    state._active_per_user.clear()
    state._active_global = 0
    try:
        assert await state.acquire_gen_slot(1, 2, 8) is True
        assert await state.acquire_gen_slot(1, 2, 8) is True
        assert await state.acquire_gen_slot(1, 2, 8) is False
        assert await state.acquire_gen_slot(2, 2, 3) is True
        assert await state.acquire_gen_slot(3, 2, 3) is False
        await state.release_gen_slot(1)
        assert await state.acquire_gen_slot(1, 2, 3) is True
    finally:
        state._active_per_user.clear()
        state._active_global = 0


def test_gen_session_ownership_404():
    from app.routers.gen.preview import _ensure_owner

    session = SimpleNamespace(user_id=1)
    _ensure_owner(session, SimpleNamespace(id=1, role="user"))
    with pytest.raises(HTTPException) as exc:
        _ensure_owner(session, SimpleNamespace(id=2, role="user"))
    assert exc.value.status_code == 404
    _ensure_owner(session, SimpleNamespace(id=2, role="admin"))
