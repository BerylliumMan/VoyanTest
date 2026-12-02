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


@pytest.mark.asyncio
async def test_client_request_control_supports_resume_stop():
    from agent.models import WSMessageType
    from agent.client_core import AgentClient

    client = AgentClient(server_url="ws://127.0.0.1:1", agent_name="t")
    client._active_batch_id = 42
    sent = []

    async def fake_send(msg_type, run_id=None, payload=None):
        sent.append((msg_type, payload))

    client._send = fake_send  # type: ignore[assignment]
    assert await client.request_batch_control("resume") is True
    assert await client.request_batch_control("pause") is True
    assert await client.request_batch_control("stop") is True
    assert await client.request_batch_control("explode") is False
    assert [p["action"] for _, p in sent] == ["resume", "pause", "stop"]
    assert all(p["batch_id"] == 42 for _, p in sent)
    assert all(t == WSMessageType.CLIENT_CONTROL for t, _ in sent)
