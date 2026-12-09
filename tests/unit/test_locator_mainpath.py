"""081：元素库候选链主路径解析与 ToolRegistry 绑定的单元测试。"""
from __future__ import annotations

import json

import pytest

from core.agent_runner.runner import ToolRegistry
from core.element_resolver import RESOLVED_SELECTOR, _extract_json, clear_resolved, resolve_candidates
from app.services.locator_heal import _candidate_from_llm


class FakeCaller:
    """模拟 MCP browser_evaluate：resolve JS 返回唯一/失败，count JS 返回 1 可见。"""

    def __init__(self, *, resolve_ok: bool = True, count: int = 1):
        self.resolve_ok = resolve_ok
        self.count = count
        self.functions: list[str] = []

    async def __call__(self, tool: str, args: dict) -> dict:
        fn = str((args or {}).get("function") or "")
        self.functions.append(fn)
        if "data-vt-resolved" in fn and "cand" in fn:
            if self.resolve_ok:
                payload = {
                    "ok": True,
                    "index": 0,
                    "candidate": {"type": "role", "role": "button", "name": "保存"},
                    "count": 1,
                    "tag": "button",
                    "text": "保存",
                }
            else:
                payload = {"ok": False, "count": 0, "trail": []}
            return {"success": True, "text": json.dumps(payload)}
        if "querySelectorAll(sel)" in fn:
            return {"success": True, "text": json.dumps(
                {"ok": True, "count": self.count, "visible": self.count if self.count else 0,
                 "first": {"tag": "button"}})}
        return {"success": True, "text": json.dumps({"ok": True})}


class FakeManager:
    def __init__(self, caller: FakeCaller):
        self._caller = caller
        self.executed: list[dict] = []

    async def call_tool(self, tool: str, args: dict) -> dict:
        return await self._caller(tool, args)

    async def execute_tool_call(self, tool_call: dict) -> dict:
        self.executed.append(dict(tool_call))
        return {"success": True, "error": None}


class TestResolveCandidates:
    @pytest.mark.asyncio
    async def test_unique_candidate_returns_marker(self):
        caller = FakeCaller()
        res = await resolve_candidates(caller, [{"type": "role", "role": "button", "name": "保存"}])
        assert res["ok"] is True
        assert res["selector"] == RESOLVED_SELECTOR
        assert res["index"] == 0

    @pytest.mark.asyncio
    async def test_empty_chain(self):
        res = await resolve_candidates(FakeCaller(), [])
        assert res["ok"] is False
        assert res["error"] == "empty_chain"

    @pytest.mark.asyncio
    async def test_not_unique(self):
        res = await resolve_candidates(FakeCaller(resolve_ok=False), [{"type": "css", "value": ".dup"}])
        assert res["ok"] is False
        assert res["error"] == "no_unique_visible_element"

    @pytest.mark.asyncio
    async def test_clear_resolved_calls_evaluate(self):
        caller = FakeCaller()
        await clear_resolved(caller)
        assert any("removeAttribute" in fn for fn in caller.functions)


class TestToolRegistryBinding:
    @pytest.mark.asyncio
    async def test_element_chain_resolved_before_click(self):
        manager = FakeManager(FakeCaller())
        registry = ToolRegistry(manager)
        result = await registry.execute({
            "action": "click",
            "element_id": 1,
            "locator_chain": [{"type": "role", "role": "button", "name": "保存"}],
        })
        assert result["success"] is True
        assert manager.executed
        assert manager.executed[0]["selector"] == RESOLVED_SELECTOR

    @pytest.mark.asyncio
    async def test_unresolved_binding_falls_back_to_selector(self):
        manager = FakeManager(FakeCaller(resolve_ok=False))
        registry = ToolRegistry(manager)
        result = await registry.execute({
            "action": "click",
            "selector": "#fallback",
            "locator_chain": [{"type": "css", "value": ".dup"}],
        })
        assert result["success"] is True
        assert manager.executed[0]["selector"] == "#fallback"

    @pytest.mark.asyncio
    async def test_unresolved_binding_without_selector_fails(self):
        manager = FakeManager(FakeCaller(resolve_ok=False))
        registry = ToolRegistry(manager)
        result = await registry.execute({
            "action": "click",
            "locator_chain": [{"type": "css", "value": ".dup"}],
        })
        assert result["success"] is False
        assert "元素库" in str(result.get("error") or "")


class TestHealCandidates:
    def test_role_candidate(self):
        assert _candidate_from_llm({"type": "role", "role": "button", "name": "登录"}) == {
            "type": "role", "role": "button", "name": "登录",
        }

    def test_testid_and_text(self):
        assert _candidate_from_llm({"type": "test_id", "value": "submit"})["type"] == "testid"
        assert _candidate_from_llm({"type": "text", "value": "保存"})["value"] == "保存"

    def test_invalid_candidate(self):
        assert _candidate_from_llm({"type": "role", "role": ""}) is None


def test_extract_mcp_double_encoded_result():
    raw = '### Result\n"{\\"ok\\":true,\\"index\\":0}"\n### Ran Playwright code'
    raw = raw.replace('\\"', '\"')
    data = _extract_json(raw)
    assert data.get("ok") is True
    assert data.get("index") == 0


def test_extract_plain_json():
    assert _extract_json('{"ok": false, "trail": []}') == {"ok": False, "trail": []}
