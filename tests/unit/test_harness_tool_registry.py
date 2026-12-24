"""098 工具注册表：43 工具、定义完整性、Profile 过滤与 ToolBus 骨架。"""

from __future__ import annotations

from types import SimpleNamespace

from core.agent_harness import config
from core.agent_harness.native_tools import NATIVE_TOOL_DEFINITIONS, NativeToolMixin
from core.agent_harness.policy import evaluate_policy
from core.agent_harness.tool_risks import WRITE_TOOLS, risk_of
from core.agent_harness.tools import TOOL_DEFINITIONS, TOOL_NAMES, ToolBus, tools_for_profile


def _by_name():
    return {d["function"]["name"]: d["function"] for d in NATIVE_TOOL_DEFINITIONS}


def test_all_43_tools_registered():
    assert len(TOOL_DEFINITIONS) == 43
    assert len(TOOL_NAMES) == 43
    assert TOOL_NAMES == config.CORE_TOOL_NAMES + config.NATIVE_TOOLS
    assert len(config.NATIVE_TOOLS) == 25
    assert set(TOOL_NAMES) == {t["function"]["name"] for t in TOOL_DEFINITIONS}


def test_native_tool_definitions_are_complete():
    assert len(NATIVE_TOOL_DEFINITIONS) == 25
    defs = _by_name()
    assert list(defs) == list(config.NATIVE_TOOLS)
    for name, fn in defs.items():
        assert fn["description"], name
        assert fn["parameters"]["type"] == "object", name
        assert isinstance(fn["parameters"]["properties"], dict), name
        assert isinstance(fn["parameters"]["required"], list), name
    assert defs["platform_case_create"]["parameters"]["required"] == ["name"]
    assert defs["platform_case_update"]["parameters"]["required"] == ["case_id"]
    assert defs["platform_case_delete"]["parameters"]["required"] == ["case_id"]
    assert defs["platform_execution_stop"]["parameters"]["required"] == ["batch_id"]
    assert defs["platform_retry_failed"]["parameters"]["required"] == ["batch_id"]
    assert defs["platform_share_report"]["parameters"]["required"] == ["batch_id"]
    assert defs["platform_report_detail"]["parameters"]["required"] == ["batch_id"]
    assert defs["platform_report_to_case"]["parameters"]["required"] == ["batch_id"]
    assert defs["platform_report_to_defect"]["parameters"]["required"] == ["batch_id"]
    assert defs["platform_profile_update"]["parameters"]["required"] == ["profile_id"]
    assert defs["platform_suggest_case_assertions"]["parameters"]["required"] == ["case_id"]
    assert defs["knowledge_add"]["parameters"]["required"] == ["title", "content"]


def test_write_tools_are_flagged_and_profiles_filtered():
    assert {n for n in TOOL_NAMES if risk_of(n) != "read"} == WRITE_TOOLS
    admin = SimpleNamespace(tool_allowlist=list(config.PLATFORM_ADMIN_TOOLS), approval_tools=list(config.NATIVE_APPROVAL_TOOLS))
    engineer = [p for p in config.BUILTIN_PROFILES if p["name"] == "test-engineer"][0]
    assert len(tools_for_profile(admin)) == 43
    assert len(tools_for_profile(engineer)) == len(engineer["tool_allowlist"]) == 34
    for name in WRITE_TOOLS:
        assert evaluate_policy(admin, name) == "approval"
    assert evaluate_policy(engineer, "platform_case_update") == "approval"
    assert evaluate_policy(engineer, "platform_case_delete") == "approval"
    assert evaluate_policy(engineer, "platform_case_health") == "allow"
    # settings 写工具不在 test-engineer 白名单
    assert evaluate_policy(engineer, "platform_settings_update_ai") == "deny"
    assert evaluate_policy(engineer, "platform_profile_update") == "deny"
    # ui-executor 只允许读工具，任何写工具一律 deny
    executor = [p for p in config.BUILTIN_PROFILES if p["name"] == "ui-executor"][0]
    for name in WRITE_TOOLS:
        assert evaluate_policy(executor, name) == "deny"


def test_toolbus_mixin_methods_and_unknown_tool():
    assert issubclass(ToolBus, NativeToolMixin)
    for attr in ("prepare_write", "apply_write", "approval_preview", "execute_approved"):
        assert callable(getattr(ToolBus, attr))
    bus = ToolBus(None, session_id="s-test", project_id=47, user_id=1)
    import asyncio

    async def _run():
        return await bus.execute("no_such_tool", {})

    out = asyncio.run(_run())
    assert out["ok"] is False and "未知工具" in out["summary"] and "duration_ms" in out
