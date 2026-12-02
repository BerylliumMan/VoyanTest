"""075：storage_state 注入单元测试。"""

from __future__ import annotations

import pytest

from core.storage_state import apply_storage_state

pytestmark = pytest.mark.unit


class _Mgr:
    def __init__(self):
        self.calls = []

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        return {"success": True}


@pytest.mark.asyncio
async def test_apply_storage_state_injects_code():
    mgr = _Mgr()
    ok = await apply_storage_state(mgr, {"cookies": [{"name": "s", "value": "1", "domain": "x", "path": "/"}], "origins": []})
    assert ok is True
    assert mgr.calls[0][0] == "browser_run_code_unsafe"
    assert "addCookies" in mgr.calls[0][1]["code"]


@pytest.mark.asyncio
async def test_apply_storage_state_empty_skips():
    mgr = _Mgr()
    assert await apply_storage_state(mgr, None) is False
    assert mgr.calls == []
