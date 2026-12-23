"""097 Harness P1 纯函数单测：规划、固化 spec、回放 URL 拼接、报告渲染。"""

from __future__ import annotations

from types import SimpleNamespace

from app.services.harness_report import generate_pdf, render_report_html
from app.services.harness_solidify import build_replay_spec, validate_solidified_case
from core.agent_harness.replay import _goto_url, _resolve_base_url
from core.agent_harness.team import _extract_verdict, parse_plan


def _ev(etype, payload):
    return SimpleNamespace(type=etype, payload=payload)


def _snap(url, title, body=""):
    return f"### Page\n- Page URL: {url}\n- Page Title: {title}\n{body}"


def test_parse_plan_accepts_json_and_falls_back():
    raw = '```json\n{"tasks":[{"title":"登录","goal":"打开登录页并登录"},{"title":"核对","goal":"核对工作台数据"},{"title":"报告","goal":"输出报告"}]}\n```'
    plan = parse_plan(raw, "总目标")
    assert [t["title"] for t in plan] == ["登录", "核对", "报告"]
    fallback = parse_plan("不是 JSON", "总目标")
    assert len(fallback) == 2
    assert fallback[0]["goal"].startswith("总目标")


def test_extract_verdict_rules():
    assert _extract_verdict("评审通过，可以交付", ["completed", "completed"], True) == "approve"
    assert _extract_verdict("发现遗漏，需要人工复核", ["completed", "completed"], True) == "needs_review"
    assert _extract_verdict("结论：不通过", ["completed", "completed"], True) == "reject"
    assert _extract_verdict("评审通过", ["failed", "completed"], True) == "needs_review"
    assert _extract_verdict("评审通过", ["failed", "failed"], True) == "reject"
    assert _extract_verdict("评审通过", ["completed"], False) == "needs_review"


def test_build_replay_spec_from_browser_events():
    session = SimpleNamespace(id="s1", title="登录流程", goal="登录并确认进入工作台")
    events = [
        _ev("tool_call", {"name": "browser_goto", "arguments": {"url": "http://127.0.0.1:8002/login"}}),
        _ev("tool_result", {"name": "browser_goto", "ok": True, "data": {"snapshot": _snap(
            "http://127.0.0.1:8002/login", "VoyanTest",
            '- textbox "用户名" [ref=e1]\n- textbox "密码" [ref=e2]\n- button "登录" [ref=e3]\n')}}),
        _ev("tool_call", {"name": "browser_fill", "arguments": {"target": "e1", "value": "admin"}}),
        _ev("tool_result", {"name": "browser_fill", "ok": True, "data": {"snapshot": _snap("http://127.0.0.1:8002/login", "VoyanTest")}}),
        _ev("tool_call", {"name": "browser_click", "arguments": {"target": "e3"}}),
        _ev("tool_result", {"name": "browser_click", "ok": True, "data": {"snapshot": _snap(
            "http://127.0.0.1:8002/dashboard", "VoyanTest 工作台",
            '- heading "工作台" [ref=e1]\n')}}),
        # 失败动作不入回放
        _ev("tool_call", {"name": "browser_click", "arguments": {"target": "e9"}}),
        _ev("tool_result", {"name": "browser_click", "ok": False, "summary": "未找到元素"}),
    ]
    spec = build_replay_spec(session, events)
    assert [s["action"] for s in spec["steps"]] == ["goto", "fill", "click"]
    goto, fill, click = spec["steps"]
    assert goto["url"] == "http://127.0.0.1:8002/login" and goto["path"] == "/login" and goto["local"] is True
    assert fill["target_info"] == {"role": "textbox", "name": "用户名"}
    assert click["target_info"] == {"role": "button", "name": "登录"}
    assert spec["target_url"] == "http://127.0.0.1:8002/dashboard"
    types = {a["type"]: a["value"] for a in spec["assertions"]}
    assert types["url_contains"] == "/dashboard"
    assert types["title_contains"] == "VoyanTest 工作台"
    assert types["heading_contains"] == "工作台"


def test_validate_solidified_case_requires_steps(tmp_path):
    class _Case:
        compiled_script = ""
        compiled_script_meta = None
        api_spec = None

    assert validate_solidified_case(_Case()) is None

    class _Case2:
        compiled_script = '{"version":1,"steps":[{"action":"goto","path":"/"}],"assertions":[]}'
        compiled_script_meta = None
        api_spec = None

    spec = validate_solidified_case(_Case2())
    assert spec is not None and spec["steps"][0]["action"] == "goto"


def test_replay_url_helpers():
    assert _resolve_base_url(None, "http://env:8002/", "http://proj:8002") == "http://env:8002"
    assert _resolve_base_url("http://batch:8002", "http://env:8002", "http://proj:8002") == "http://batch:8002"
    assert _resolve_base_url(None, None, "http://proj:8002") == "http://proj:8002"
    assert _goto_url({"path": "/login"}, "http://127.0.0.1:8002") == "http://127.0.0.1:8002/login"
    assert _goto_url({"url": "https://example.com/x"}, "") == "https://example.com/x"


def test_report_html_and_pdf_render():
    context = {
        "kind": "session",
        "title": "登录流程会话",
        "goal": "登录并核对工作台",
        "status": "completed",
        "status_label": "已完成",
        "profile_name": "执行工程师",
        "project_name": "046-UI-verify",
        "model": "deepseek-v4.1-flash",
        "started_at": "2026-12-23 17:00:00",
        "finished_at": "2026-12-23 17:01:00",
        "duration": "1 分钟",
        "verdict": None,
        "verdict_label": "",
        "summary": "登录成功并核对工作台",
        "elapsed_seconds": 60,
        "turn_count": 3,
        "tool_call_count": 2,
        "events": [
            {"seq": 1, "type": "tool_call", "label": "调用工具", "summary": "调用 browser_goto", "created_at": "17:00:01"},
        ],
        "screenshots": [],
        "artifacts": [],
        "tasks": [],
        "messages": [{"role": "assistant", "content": "已登录并确认工作台。", "created_at": "17:01:00"}],
        "knowledge": [{"title": "登录要点", "content": "admin 登录后进入 /dashboard"}],
        "generated_at": "2026-12-23 17:02:00",
        "share_token": None,
    }
    html = render_report_html(context)
    assert "登录流程会话" in html
    assert "登录成功并核对工作台" in html
    assert "登录要点" in html
    pdf = generate_pdf(context)
    assert pdf[:5] == b"%PDF-"
    assert len(pdf) > 1000


def test_parse_tool_arguments_robust_for_real_models():
    """097：部分模型把 arguments 二次编码/带真实换行，或把 finish JSON 包成字符串。"""
    from core.agent_harness.llm import parse_tool_arguments

    assert parse_tool_arguments('{"url": "http://x"}', "browser_goto") == {"url": "http://x"}
    # 二次编码
    assert parse_tool_arguments('"{\\"status\\": \\"completed\\", \\"summary\\": \\"ok\\"}"', "finish") == {
        "status": "completed",
        "summary": "ok",
    }
    # 带真实换行的 summary（部分模型 JSON 不严格）
    assert parse_tool_arguments('{"status": "completed", "summary": "第一行\n第二行"}', "finish")["summary"] == "第一行\n第二行"
    # 坏 JSON 兜底：仍能提取 finish 的 status/summary
    raw = '{"status":"completed","summary":"结论：通过\\n证据：截图"} trailing'
    parsed = parse_tool_arguments(raw, "finish")
    assert parsed["status"] == "completed"
    assert "结论：通过" in parsed["summary"]
    # 非 finish 的坏 JSON 保留 _raw 便于排查
    assert parse_tool_arguments("{bad json", "browser_click") == {"_raw": "{bad json"}


def test_finish_without_summary_falls_back_to_assistant_text():
    """097：模型调用 finish 漏传 summary 时，用最后一条助手正文作为结论，避免「会话结束」。"""
    import asyncio
    from types import SimpleNamespace

    from core.agent_harness.context import ContextBuilder
    from core.agent_harness.loop import AgentLoop

    class Runtime:
        session_id = "s-fallback"

        def __init__(self):
            self.status = "running"

        async def emit(self, type_, payload=None, summary=None):
            return 1

        async def get_status(self):
            return self.status

        async def set_status(self, status):
            self.status = status

        async def take_steering(self):
            return []

        async def heartbeat(self):
            return None

        async def record_artifact(self, kind, name, path=None, meta=None):
            return None

    class Gateway:
        def __init__(self):
            self.calls = 0

        async def chat(self, messages, tools):
            self.calls += 1
            return {
                "content": "评审结论：通过。三个子任务均完成且证据充分。",
                "tool_calls": [{"name": "finish", "arguments": {"status": "completed", "summary": ""}}],
                "usage": {"total_tokens": 10},
            }

    class ToolBus:
        async def execute(self, name, args):
            return {"ok": True, "summary": "会话结束", "data": {"status": "completed", "summary": ""}, "finish": True}

    loop = AgentLoop(
        runtime=Runtime(),
        gateway=Gateway(),
        toolbus=ToolBus(),
        context=ContextBuilder(profile=SimpleNamespace(system_prompt="你是审阅者。"), goal="评审"),
        tools=[],
        policy=lambda _loop, _name: "allow",
        max_turns=3,
        max_tool_calls=5,
    )
    result = asyncio.run(loop.run())
    assert result.status == "completed"
    assert "评审结论：通过" in result.summary
    assert result.summary != "会话结束"
