"""092 Agent Harness Kernel 单测：policy/context/loop。"""

from __future__ import annotations

import pytest

from core.agent_harness.context import ContextBuilder
from core.agent_harness.loop import AgentLoop
from core.agent_harness.policy import evaluate_policy


class FakeProfile:
    def __init__(self, allow=None, approval=None):
        self.tool_allowlist = allow or ["browser_click", "finish"]
        self.approval_tools = approval or []
        self.system_prompt = "你是测试 Agent"


class FakeRuntime:
    def __init__(self, statuses=None):
        self.events = []
        self.status = "queued"
        self.statuses = list(statuses or [])
        self.steering = []
        self.approvals = []
        self.artifacts = []
        self._approval_verdict = "approved"

    async def emit(self, type_, payload=None, summary=None):
        self.events.append({"type": type_, "payload": payload or {}, "summary": summary})
        return len(self.events)

    async def get_status(self):
        if self.statuses:
            return self.statuses.pop(0)
        return self.status

    async def set_status(self, status):
        self.status = status

    async def take_steering(self):
        items, self.steering = self.steering, []
        return items

    async def create_approval(self, tool_name, arguments, event_seq):
        approval = {"id": len(self.approvals) + 1, "tool_name": tool_name, "arguments": arguments}
        self.approvals.append(approval)
        return approval

    async def wait_approval(self, approval_id, timeout_s):
        return self._approval_verdict

    async def record_artifact(self, kind, name, path=None, meta=None):
        self.artifacts.append({"kind": kind, "name": name})

    async def heartbeat(self):
        return None


class FakeGateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.model = "fake-model"

    async def chat(self, messages, tools=None, **_kwargs):
        self.calls.append({"messages": messages, "tools": tools})
        return self.responses.pop(0)


class FakeToolBus:
    def __init__(self, results=None):
        self.results = list(results or [])
        self.calls = []

    async def execute(self, name, args):
        self.calls.append((name, args))
        if self.results:
            return self.results.pop(0)
        return {"ok": True, "summary": "ok"}


def make_loop(gateway, toolbus, runtime, profile, *, max_turns=5, max_tool_calls=10):
    ctx = ContextBuilder(profile=profile, goal="完成任务", tools=[])
    return AgentLoop(
        runtime=runtime,
        gateway=gateway,
        toolbus=toolbus,
        context=ctx,
        tools=[],
        policy=lambda _loop, name: evaluate_policy(profile, name),
        max_turns=max_turns,
        max_tool_calls=max_tool_calls,
        timeout_s=60,
    )


def test_policy_allow_approval_deny():
    profile = FakeProfile(allow=["browser_click", "finish"], approval=["browser_click"])
    assert evaluate_policy(profile, "browser_click") == "approval"
    assert evaluate_policy(profile, "browser_goto") == "deny"
    assert evaluate_policy(profile, "finish") == "allow"


def test_context_compaction():
    profile = FakeProfile()
    ctx = ContextBuilder(profile=profile, goal="目标", max_steps=4)
    for i in range(10):
        ctx.add_step("工具", f"step-{i}")
    messages = ctx.build()
    text = messages[-1]["content"]
    assert "早期步骤摘要" in text
    assert "step-9" in text
    assert len(text) < 5000


@pytest.mark.asyncio
async def test_loop_finish():
    runtime = FakeRuntime()
    gateway = FakeGateway(
        [
            {"content": "开始", "tool_calls": [{"id": "1", "name": "finish", "arguments": {"status": "completed", "summary": "完成啦"}}], "usage": {}},
        ]
    )
    toolbus = FakeToolBus([{"ok": True, "summary": "完成啦", "data": {"status": "completed", "summary": "完成啦"}, "finish": True}])
    loop = make_loop(gateway, toolbus, runtime, FakeProfile())
    result = await loop.run()
    assert result.status == "completed"
    assert result.summary == "完成啦"
    assert any(e["type"] == "session_started" for e in runtime.events)
    assert any(e["type"] == "tool_result" for e in runtime.events)


@pytest.mark.asyncio
async def test_loop_denied_tool_then_finish():
    runtime = FakeRuntime()
    gateway = FakeGateway(
        [
            {"content": "想跳转", "tool_calls": [{"id": "1", "name": "browser_goto", "arguments": {"url": "http://x"}}], "usage": {}},
            {"content": "结束", "tool_calls": [{"id": "2", "name": "finish", "arguments": {"status": "failed", "summary": "无权限"}}], "usage": {}},
        ]
    )
    toolbus = FakeToolBus([{"ok": True, "summary": "done", "data": {"status": "failed", "summary": "无权限"}, "finish": True}])
    loop = make_loop(gateway, toolbus, runtime, FakeProfile())
    result = await loop.run()
    assert result.status == "failed"
    assert toolbus.calls == [("finish", {"status": "failed", "summary": "无权限"})]
    denied = [e for e in runtime.events if e["type"] == "tool_result" and e["payload"].get("ok") is False]
    assert denied and "白名单" in denied[0]["payload"]["summary"]


@pytest.mark.asyncio
async def test_loop_approval_rejected_does_not_execute():
    runtime = FakeRuntime()
    runtime._approval_verdict = "rejected"
    profile = FakeProfile(allow=["browser_click", "finish"], approval=["browser_click"])
    gateway = FakeGateway(
        [
            {"content": "点击", "tool_calls": [{"id": "1", "name": "browser_click", "arguments": {"target": "e1"}}], "usage": {}},
            {"content": "结束", "tool_calls": [{"id": "2", "name": "finish", "arguments": {"status": "completed", "summary": "ok"}}], "usage": {}},
        ]
    )
    toolbus = FakeToolBus([{"ok": True, "summary": "done", "data": {"status": "completed", "summary": "ok"}, "finish": True}])
    loop = make_loop(gateway, toolbus, runtime, profile)
    result = await loop.run()
    assert result.status == "completed"
    assert toolbus.calls == [("finish", {"status": "completed", "summary": "ok"})]
    assert runtime.approvals and runtime.approvals[0]["tool_name"] == "browser_click"
    assert any(e["type"] == "approval_required" for e in runtime.events)
    assert any(e["type"] == "approval_result" for e in runtime.events)


@pytest.mark.asyncio
async def test_loop_paused_then_running():
    runtime = FakeRuntime(statuses=["running", "paused", "running", "running"])
    gateway = FakeGateway(
        [
            {"content": "结束", "tool_calls": [{"id": "1", "name": "finish", "arguments": {"status": "completed", "summary": "ok"}}], "usage": {}},
        ]
    )
    toolbus = FakeToolBus([{"ok": True, "summary": "done", "data": {"status": "completed", "summary": "ok"}, "finish": True}])
    loop = make_loop(gateway, toolbus, runtime, FakeProfile())
    result = await loop.run()
    assert result.status == "completed"


@pytest.mark.asyncio
async def test_loop_max_turns():
    runtime = FakeRuntime()
    response = {"content": "继续", "tool_calls": [{"id": "x", "name": "browser_click", "arguments": {"target": "e1"}}], "usage": {}}
    gateway = FakeGateway([dict(response) for _ in range(3)])
    toolbus = FakeToolBus([{"ok": True, "summary": "clicked"} for _ in range(3)])
    loop = make_loop(gateway, toolbus, runtime, FakeProfile(), max_turns=3)
    result = await loop.run()
    assert result.status == "failed"
    assert result.error == "max_turns"


def test_toolbus_dispatch_platform_prefix(tmp_path, monkeypatch):
    """platform_xxx 对外名必须能派发到内部 _xxx 处理器（092 真机回归）。"""
    import asyncio

    from core.agent_harness.tools import ToolBus

    bus = ToolBus(None, session_id="s1", artifacts_dir=str(tmp_path))

    async def fake_list_cases(_args):
        return {"ok": True, "summary": "cases", "data": []}

    monkeypatch.setattr(bus, "_list_cases", fake_list_cases, raising=False)

    res = asyncio.run(bus.execute("platform_list_cases", {"project_id": 1}))
    assert res["ok"] is True
    assert res["summary"] == "cases"
    assert res["duration_ms"] >= 0

    unknown = asyncio.run(bus.execute("platform_nope", {}))
    assert unknown["ok"] is False
    assert "未知工具" in unknown["summary"]
