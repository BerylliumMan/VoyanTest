"""092 Agent Harness AgentLoop。

一次会话 = 多轮（turn）：
- 检查控制（pause/stop）
- 吸收运行中用户消息（steering）
- 构建上下文 → 模型决策
- 工具策略（allow/approval/deny）→ 执行 → 记录事件
- 直到 finish / 预算耗尽 / 用户停止

Runtime 由 runner.py 提供，负责 DB 事件、状态、审批与工具执行；
本模块保持可注入，便于单测（fake gateway/tools/runtime）。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

logger = logging.getLogger(__name__)

_SECRET_KEYS = {"password", "passwd", "token", "authorization", "cookie", "cookies", "secret", "api_key"}


def redact(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "..."
    if isinstance(value, dict):
        return {
            str(k): ("******" if str(k).lower() in _SECRET_KEYS else redact(v, depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v, depth + 1) for v in value[:50]]
    if isinstance(value, str) and len(value) > 4000:
        return value[:4000] + "...(截断)"
    return value


class HarnessRuntime(Protocol):
    session_id: str

    async def emit(self, type_: str, payload: dict | None = None, summary: str | None = None) -> int: ...

    async def get_status(self) -> str: ...

    async def set_status(self, status: str) -> None: ...

    async def take_steering(self) -> list[str]: ...

    async def create_approval(self, tool_name: str, arguments: dict, event_seq: int) -> dict: ...

    async def wait_approval(self, approval_id: int, timeout_s: float) -> str: ...

    async def record_artifact(self, kind: str, name: str, path: str | None = None, meta: dict | None = None) -> None: ...

    async def heartbeat(self) -> None: ...


@dataclass
class LoopResult:
    status: str
    summary: str = ""
    turns: int = 0
    tool_calls: int = 0
    error: str | None = None
    usage: dict = field(default_factory=dict)


class AgentLoop:
    def __init__(
        self,
        *,
        runtime: HarnessRuntime,
        gateway,
        toolbus,
        context,
        tools: list[dict],
        policy,
        max_turns: int = 20,
        max_tool_calls: int = 60,
        timeout_s: int = 900,
        poll_interval_s: float = 1.0,
        approval_timeout_s: float = 600,
    ):
        self.runtime = runtime
        self.gateway = gateway
        self.toolbus = toolbus
        self.context = context
        self.tools = tools
        self.policy = policy
        self.max_turns = max(1, int(max_turns))
        self.max_tool_calls = max(1, int(max_tool_calls))
        self.timeout_s = max(30, int(timeout_s))
        self.poll_interval_s = poll_interval_s
        self.approval_timeout_s = approval_timeout_s
        self.result = LoopResult(status="failed")
        self._stop_requested = False

    async def _wait_control(self) -> str:
        """处理 pause：暂停时循环等待；返回 running/stopped。"""
        while True:
            status = await self.runtime.get_status()
            if status in ("stopping", "cancelled", "completed", "failed", "interrupted"):
                return "stopped"
            if status == "paused":
                await self.runtime.heartbeat()
                await asyncio.sleep(self.poll_interval_s)
                continue
            return "running"

    async def run(self) -> LoopResult:
        started = time.monotonic()
        turns = 0
        tool_calls = 0
        usage_total = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        # 093：启动前若已被停止/暂停，不再把状态覆盖回 running（暂停由 _wait_control 处理）
        _init_status = await self.runtime.get_status()
        if _init_status in ("stopping", "cancelled", "completed", "failed", "interrupted"):
            self.result = LoopResult("cancelled", "用户停止", 0, 0, None, usage_total)
            return self.result
        await self.runtime.emit("session_started", {"goal": self.context.goal}, summary="会话开始")
        last_assistant_text = ""

        try:
            for turn in range(1, self.max_turns + 1):
                if time.monotonic() - started > self.timeout_s:
                    self.result = LoopResult("failed", "会话超时", turns, tool_calls, "timeout", usage_total)
                    return self.result
                if await self._wait_control() == "stopped":
                    self.result = LoopResult("cancelled", "用户停止", turns, tool_calls, None, usage_total)
                    return self.result

                for text in await self.runtime.take_steering():
                    self.context.add_user_message(text)
                    await self.runtime.emit("steering", {"content": text[:1000]}, summary=f"用户插话：{text[:100]}")

                await self.runtime.heartbeat()
                messages = self.context.build()
                try:
                    response = await self.gateway.chat(messages, self.tools)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("Agent 模型调用失败 session=%s", self.runtime.session_id)
                    self.result = LoopResult("failed", "模型调用失败", turns, tool_calls, str(exc)[:1000], usage_total)
                    await self.runtime.emit("error", {"error": str(exc)[:1000]}, summary=f"模型调用失败：{exc}"[:500])
                    return self.result

                turns += 1
                usage = response.get("usage") or {}
                for key in usage_total:
                    usage_total[key] += int(usage.get(key) or 0)
                content = (response.get("content") or "").strip()
                if content:
                    last_assistant_text = content
                await self.runtime.emit("llm_response", {"tokens": usage, "content": content[:1000]})
                if content:
                    self.context.add_step("思考", content)
                    await self.runtime.emit("thought", {"content": content}, summary=content[:500])

                calls = [c for c in (response.get("tool_calls") or []) if c.get("name")]
                if not calls:
                    self.context.add_step("系统", "没有调用工具；请继续操作，或调用 finish 结束。")
                    await self.runtime.emit("assistant_message", {"content": content}, summary=(content or "")[:300])
                    if turn >= self.max_turns:
                        break
                    continue

                await self.runtime.emit(
                    "checkpoint",
                    {"turn": turns, "tool_calls": tool_calls, "remaining_turns": self.max_turns - turn},
                    summary=f"第 {turns} 轮检查点",
                )

                for call in calls[:1]:  # P0：每轮只执行一个工具
                    name = str(call["name"])
                    args = call.get("arguments") or {}
                    if tool_calls >= self.max_tool_calls:
                        self.result = LoopResult("failed", "工具调用预算耗尽", turns, tool_calls, "max_tool_calls", usage_total)
                        return self.result
                    tool_calls += 1
                    decision = self.policy(self, name) if callable(self.policy) else "allow"
                    tool_seq = await self.runtime.emit(
                        "tool_call",
                        {"name": name, "arguments": redact(args)},
                        summary=f"调用 {name}",
                    )
                    if decision == "deny":
                        result = {"ok": False, "summary": f"工具 {name} 不在当前 Profile 白名单中"}
                    elif decision == "approval":
                        # 098：写工具先预演（不得写库）；预演失败直接回传，不发起审批
                        preview_fn = getattr(self.toolbus, "approval_preview", None)
                        preview = await preview_fn(name, args) if callable(preview_fn) else {"ok": True}
                        if preview.get("ok") is False:
                            result = {
                                "ok": False,
                                "summary": str(preview.get("summary") or f"工具 {name} 预检未通过"),
                                "data": preview.get("data"),
                            }
                            self.context.add_step(
                                "工具",
                                self.context.tool_result_text(name, result),
                            )
                            await self.runtime.emit(
                                "tool_result",
                                {
                                    "name": name,
                                    "ok": False,
                                    "summary": str(result.get("summary") or "")[:1000],
                                    "data": redact(result.get("data")),
                                    "duration_ms": result.get("duration_ms"),
                                },
                                summary=f"{name} 失败：{str(result.get('summary') or '')[:200]}",
                            )
                            continue
                        approval = await self.runtime.create_approval(name, redact(args), int(tool_seq or 0))
                        approval_payload = {
                            "approval_id": approval.get("id"),
                            "tool": name,
                            "arguments": redact(args),
                        }
                        if preview.get("risk"):
                            approval_payload["risk"] = preview.get("risk")
                        if preview.get("preview") is not None:
                            approval_payload["preview"] = redact(preview.get("preview"))
                        if preview.get("before") is not None:
                            approval_payload["before"] = redact(preview.get("before"))
                        if preview.get("after") is not None:
                            approval_payload["after"] = redact(preview.get("after"))
                        await self.runtime.emit(
                            "approval_required",
                            approval_payload,
                            summary=f"等待审批：{name}",
                        )
                        await self.runtime.set_status("waiting_approval")
                        verdict = await self.runtime.wait_approval(int(approval.get("id") or 0), self.approval_timeout_s)
                        current_status = await self.runtime.get_status()
                        await self.runtime.emit(
                            "approval_result",
                            {"approval_id": approval.get("id"), "tool": name, "status": verdict},
                            summary=f"审批结果：{verdict}",
                        )
                        if current_status in ("stopping", "cancelled", "completed", "failed", "interrupted"):
                            stop_status = "cancelled" if current_status in ("stopping", "cancelled") else current_status
                            self.result = LoopResult(
                                stop_status,
                                "会话在等待审批期间被停止",
                                turns,
                                tool_calls,
                                None,
                                usage_total,
                            )
                            return self.result
                        if current_status == "waiting_approval":
                            await self.runtime.set_status("running")
                        if verdict != "approved":
                            result = {"ok": False, "summary": f"用户未批准工具 {name}（{verdict}）"}
                            self.context.add_step("工具", result["summary"])
                            await self.runtime.emit("tool_result", {"name": name, **result})
                            continue
                        approved_fn = getattr(self.toolbus, "execute_approved", None)
                        if callable(approved_fn):
                            result = await approved_fn(name, args)
                        else:
                            result = await self.toolbus.execute(name, args)
                    else:
                        result = await self.toolbus.execute(name, args)

                    ok = bool(result.get("ok"))
                    self.context.add_step(
                        "工具",
                        self.context.tool_result_text(name, {"ok": ok, "summary": result.get("summary"), "data": result.get("data")}),
                    )
                    await self.runtime.emit(
                        "tool_result",
                        {
                            "name": name,
                            "ok": ok,
                            "summary": str(result.get("summary") or "")[:1000],
                            "data": redact(result.get("data")),
                            "duration_ms": result.get("duration_ms"),
                        },
                        summary=f"{name} {'成功' if ok else '失败'}：{str(result.get('summary') or '')[:200]}",
                    )
                    if name == "browser_screenshot" and result.get("data", {}).get("name"):
                        await self.runtime.record_artifact(
                            "screenshot",
                            result["data"]["name"],
                            path=result["data"].get("path"),
                            meta={"tool": name},
                        )

                    if result.get("finish"):
                        status = str((result.get("data") or {}).get("status") or "completed")
                        status = "completed" if status == "completed" else "failed"
                        # 097：部分模型调用 finish 时漏传 summary，用最后一次助手正文兜底，避免团队/报告只显示「会话结束」
                        finish_summary = str((result.get("data") or {}).get("summary") or "").strip()
                        if not finish_summary:
                            finish_summary = last_assistant_text.strip()[:4000]
                        if not finish_summary:
                            finish_summary = str(result.get("summary") or "")
                        self.result = LoopResult(
                            status,
                            finish_summary,
                            turns,
                            tool_calls,
                            None,
                            usage_total,
                        )
                        return self.result

            self.result = LoopResult("failed", "达到最大轮次仍未完成", turns, tool_calls, "max_turns", usage_total)
            return self.result
        finally:
            self.result.turns = turns
            self.result.tool_calls = tool_calls
            self.result.usage = usage_total
