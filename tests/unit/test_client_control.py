"""077：客户端界面暂停/停止控制消息。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_client_control_requires_batch_id():
    from agent.router import _handle_client_control

    ok, detail = await _handle_client_control("pause", None)
    assert ok is False and "batch_id" in detail
    ok, detail = await _handle_client_control("pause", "abc")
    assert ok is False and "batch_id" in detail


@pytest.mark.asyncio
async def test_client_control_unknown_action():
    from agent.router import _handle_client_control

    ok, detail = await _handle_client_control("explode", 123)
    assert ok is False
