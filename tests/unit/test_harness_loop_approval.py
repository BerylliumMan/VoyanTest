"""098 loop 审批协议：预演失败不发起审批；批准后走 execute_approved；旧 FakeToolBus 兼容。"""

from __future__ import annotations

import pytest

from tests.unit.test_agent_harness import (
    FakeGateway,
    FakeProfile,
    FakeRuntime,
    FakeToolBus,
    make_loop,
)


class PreviewToolBus:
    def __init__(self, preview=None):
        self.preview = preview or {
            "ok": True,
            "summary": "将修改用例 805",
            "risk": "write",
            "preview": {"tool": "platform_case_update", "changes": [{"field": "name"}]},
            "before": {"name": "旧名称"},
            "after": {"name": "新名称"},
        }
        self.previewed = []
        self.approved = []
        self.executed = []

    async def approval_preview(self, name, args):
        self.previewed.append((name, args))
        return self.preview

    async def execute_approved(self, name, args):
        self.approved.append((name, args))
        return {"ok": True, "summary": "已更新用例 805", "data": {"entity_id": 805}}

    async def execute(self, name, args):
        self.executed.append((name, args))
        if name == "finish":
            return {"ok": True, "summary": "ok", "data": {"status": "completed", "summary": "ok"}, "finish": True}
        return {"ok": True, "summary": "ok"}


def _profile():
    return FakeProfile(allow=["platform_case_update", "finish"], approval=[])


@pytest.mark.asyncio
async def test_approval_preview_is_passed_to_event_and_approved_executes():
    runtime = FakeRuntime()
    gateway = FakeGateway(
        [
            {"content": "改个名", "tool_calls": [{"id": "1", "name": "platform_case_update", "arguments": {"case_id": 805, "name": "新名称"}}], "usage": {}},
            {"content": "结束", "tool_calls": [{"id": "2", "name": "finish", "arguments": {"status": "completed", "summary": "改好了"}}], "usage": {}},
        ]
    )
    toolbus = PreviewToolBus()
    result = await make_loop(gateway, toolbus, runtime, _profile()).run()
    assert result.status == "completed"
    assert toolbus.previewed == [("platform_case_update", {"case_id": 805, "name": "新名称"})]
    assert toolbus.approved == [("platform_case_update", {"case_id": 805, "name": "新名称"})]
    # finish 走普通 execute，不经过审批
    assert toolbus.executed == [("finish", {"status": "completed", "summary": "改好了"})]
    assert runtime.approvals and runtime.approvals[0]["tool_name"] == "platform_case_update"
    required = [e for e in runtime.events if e["type"] == "approval_required"]
    assert len(required) == 1
    payload = required[0]["payload"]
    assert payload["risk"] == "write"
    assert payload["preview"]["changes"] == [{"field": "name"}]
    assert payload["before"] == {"name": "旧名称"}
    assert payload["after"] == {"name": "新名称"}


@pytest.mark.asyncio
async def test_preview_failure_skips_approval_and_executes_next_tool():
    runtime = FakeRuntime()
    gateway = FakeGateway(
        [
            {"content": "改个名", "tool_calls": [{"id": "1", "name": "platform_case_update", "arguments": {"case_id": 999, "name": "x"}}], "usage": {}},
            {"content": "结束", "tool_calls": [{"id": "2", "name": "finish", "arguments": {"status": "completed", "summary": "算了"}}], "usage": {}},
        ]
    )
    toolbus = PreviewToolBus(preview={"ok": False, "summary": "用例不存在: 999"})
    result = await make_loop(gateway, toolbus, runtime, _profile()).run()
    assert result.status == "completed"
    assert runtime.approvals == []
    assert toolbus.approved == []
    assert not any(e["type"] == "approval_required" for e in runtime.events)
    failed = [e for e in runtime.events if e["type"] == "tool_result" and e["payload"]["name"] == "platform_case_update"]
    assert failed and failed[0]["payload"]["ok"] is False
    assert "用例不存在" in failed[0]["payload"]["summary"]


@pytest.mark.asyncio
async def test_legacy_toolbus_without_approval_hooks_still_executes():
    runtime = FakeRuntime()
    profile = FakeProfile(allow=["browser_click", "finish"], approval=["browser_click"])
    gateway = FakeGateway(
        [
            {"content": "点击", "tool_calls": [{"id": "1", "name": "browser_click", "arguments": {"target": "e1"}}], "usage": {}},
            {"content": "结束", "tool_calls": [{"id": "2", "name": "finish", "arguments": {"status": "completed", "summary": "ok"}}], "usage": {}},
        ]
    )
    legacy = FakeToolBus(
        [
            {"ok": True, "summary": "clicked"},
            {"ok": True, "summary": "ok", "data": {"status": "completed", "summary": "ok"}, "finish": True},
        ]
    )
    result = await make_loop(gateway, legacy, runtime, profile).run()
    assert result.status == "completed"
    assert legacy.calls == [("browser_click", {"target": "e1"}), ("finish", {"status": "completed", "summary": "ok"})]
