"""096 Harness 工作台回归：API 用例步骤展开、模型重试、审批文件同步。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from core.agent_harness.llm import ModelGateway
from core.agent_harness.tools import case_steps_for_agent


def test_case_steps_for_agent_expands_api_steps():
    """接口用例的步骤在 api_spec.steps；应展开为 1 步并带断言摘要。"""
    case = SimpleNamespace(
        case_kind="api",
        steps=[],
        api_spec={
            "steps": [
                {
                    "name": "健康检查",
                    "order": 1,
                    "request": {"method": "get", "url": "{{base_url}}/health"},
                    "assertions": [
                        {"name": "状态码", "type": "status_code", "expected": "200", "condition": "equals", "enable": True},
                        {"name": "跳过", "type": "status_code", "expected": "500", "condition": "equals", "enable": False},
                    ],
                }
            ]
        },
    )
    steps = case_steps_for_agent(case)
    assert len(steps) == 1
    assert steps[0]["action"] == "api"
    assert steps[0]["target"] == "GET {{base_url}}/health"
    assert steps[0]["value"] == "健康检查"
    assert steps[0]["expected"] == ["状态码: equals 200"]


def test_case_steps_for_agent_keeps_ui_steps():
    case = SimpleNamespace(
        case_kind="functional",
        steps=[
            SimpleNamespace(
                step_order=2,
                action="click",
                target="登录",
                value=None,
                expected_result=None,
                selector="#login",
                structured_step={"action": "click", "target_name": "登录按钮", "selector": "#login"},
            )
        ],
        api_spec={},
    )
    steps = case_steps_for_agent(case)
    assert len(steps) == 1
    assert steps[0]["order"] == 2
    assert steps[0]["action"] == "click"
    assert steps[0]["target"] == "登录"
    assert steps[0]["selector"] == "#login"


def test_model_gateway_retries_connection_error(monkeypatch):
    """模型连接抖动（status 为空）应重试；第 3 次成功。"""
    calls = {"n": 0}

    class _Completions:
        async def create(self, **_kwargs):
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("Connection error.")
            msg = SimpleNamespace(content="done", tool_calls=[])
            return SimpleNamespace(
                choices=[SimpleNamespace(message=msg)],
                usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            )

    client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    gateway = ModelGateway(client=client, model="fake-model")

    async def _fake_sleep(_seconds):
        return None

    monkeypatch.setattr("core.agent_harness.llm.asyncio.sleep", _fake_sleep)
    result = asyncio.run(gateway.chat([{"role": "user", "content": "hi"}]))
    assert calls["n"] == 3
    assert result["content"] == "done"


def test_file_approval_roundtrip(tmp_path, monkeypatch):
    """服务端同步写文件审批后，等待方应被唤醒（同步函数，不能 await）。"""
    monkeypatch.setenv("HARNESS_APPROVAL_DIR", str(tmp_path))
    from core.agent_harness.approval import decide_file_approval, request_agent_approval

    async def _scenario():
        task = asyncio.create_task(
            request_agent_approval("sess-1", 9, tool_name="platform_run_case", arguments={"case_id": 1}, timeout_s=5)
        )
        for _ in range(60):
            await asyncio.sleep(0.02)
            if list(tmp_path.glob("*.json")):
                break
        decide_file_approval("sess-1", 9, approved=True, comment="ok")
        return await task

    assert asyncio.run(_scenario()) == "approved"
