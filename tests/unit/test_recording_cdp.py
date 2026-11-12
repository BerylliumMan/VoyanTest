"""056 P0：录制 CDP 端点解析（shared-CDP manager）。"""

from __future__ import annotations

import httpx
import pytest

from core.cdp_session import CDPRecordingSession


class _FakeResponse:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._data


class _FakeClient:
    def __init__(self, lists, created=None):
        self.lists = list(lists)
        self.created = created
        self.get_calls = 0
        self.put_calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def get(self, url):
        self.get_calls += 1
        return _FakeResponse(self.lists.pop(0) if len(self.lists) > 1 else self.lists[0])

    async def put(self, url):
        self.put_calls += 1
        return _FakeResponse(self.created or {})


def test_pick_page_ws_prefers_real_page():
    targets = [
        {"type": "page", "url": "about:blank", "webSocketDebuggerUrl": "ws://blank"},
        {"type": "page", "url": "http://x/", "webSocketDebuggerUrl": "ws://real"},
        {"type": "browser", "webSocketDebuggerUrl": "ws://browser"},
    ]
    assert CDPRecordingSession._pick_page_ws(targets) == "ws://real"


@pytest.mark.asyncio
async def test_resolve_cdp_ws_uses_page_target(monkeypatch):
    fake = _FakeClient(
        [[
            {"type": "page", "url": "http://x/", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/1"},
        ]]
    )
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: fake)
    session = CDPRecordingSession("t1")
    ws = await session._resolve_cdp_ws("http://127.0.0.1:9222")
    assert ws == "ws://127.0.0.1:9222/devtools/page/1"
    assert fake.put_calls == 0


@pytest.mark.asyncio
async def test_resolve_cdp_ws_creates_page_when_missing(monkeypatch):
    fake = _FakeClient(
        [[], [{"type": "page", "url": "about:blank", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/2"}]],
        created={"webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/2"},
    )
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: fake)
    session = CDPRecordingSession("t2")
    ws = await session._resolve_cdp_ws("http://127.0.0.1:9222")
    assert ws == "ws://127.0.0.1:9222/devtools/page/2"
    assert fake.put_calls == 1


@pytest.mark.asyncio
async def test_attach_manager_uses_cdp_url(monkeypatch):
    session = CDPRecordingSession("t3")

    class _Manager:
        cdp_url = "http://127.0.0.1:9222"
        session = object()

        async def call_tool(self, name, args):
            raise AssertionError("不应再依赖 browser_cdp_session")

    async def _fake_resolve(base, target_url=None):
        assert base == "http://127.0.0.1:9222"
        return "ws://127.0.0.1:9222/devtools/page/9"

    async def _fake_open(ws):
        session._opened = ws

    monkeypatch.setattr(session, "_resolve_cdp_ws", _fake_resolve)
    monkeypatch.setattr(session, "_open_websocket", _fake_open)
    ok = await session._attach_cdp(_Manager())
    assert ok is True
    assert session._opened == "ws://127.0.0.1:9222/devtools/page/9"


@pytest.mark.asyncio
async def test_attach_manager_without_cdp_url_fails_clearly():
    session = CDPRecordingSession("t4")

    class _Manager:
        cdp_url = None
        session = object()

        async def call_tool(self, name, args):
            return {}

    ok = await session._attach_cdp(_Manager())
    assert ok is False
