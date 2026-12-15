from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.harness.context import RunContext
from core.harness.graph import StepGraph, save_checkpoint
from core.harness.tools import ToolInvoker
from core.harness.trace import TraceRecorder

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class HarnessRunner:
    """083 harness 执行器：策略/工具/校验/检查点/trace。"""

    def __init__(self, context: RunContext, graph: StepGraph, *, trace_path: str | Path | None = None):
        self.context = context
        self.graph = graph
        self.artifacts_dir = Path(context.artifacts_dir)
        trace_path = trace_path or (self.artifacts_dir / "trace.jsonl")
        self.trace = TraceRecorder(context.run_id, trace_path)
        self._stopped = False

    def stop(self) -> None:
        self._stopped = True

    def _policy_error(self, started: float) -> str | None:
        if self._stopped or self.context.status == "STOPPING":
            return "收到停止请求"
        if self.graph.cursor >= self.context.max_steps:
            return f"超过最大步数限制 {self.context.max_steps}"
        if time.monotonic() - started > self.context.timeout_s:
            return f"超过执行总超时 {self.context.timeout_s}s"
        return None

    def _requires_approval(self, node) -> bool:
        from app.config import get_settings

        settings = get_settings()
        if not bool(getattr(settings, "harness_approval_enabled", False)):
            return False
        if bool(getattr(node, "requires_approval", False)) or bool(node.params.get("requires_approval")):
            return True
        from core.harness.approval import parse_actions

        return node.action in parse_actions(getattr(settings, "harness_approval_actions", ""))

    async def _wait_approval(self, node) -> tuple[bool, str]:
        """等待人工审批；返回 (是否通过, 拒绝原因)。"""
        from app.config import get_settings
        from core.harness.approval import clear, request_decision

        settings = get_settings()
        self.context.status = "WAITING_APPROVAL"
        save_checkpoint(self.artifacts_dir, self.context, self.graph)
        self.trace.record("approval_required", node_id=node.node_id, order=node.order,
                          action=node.action, description=node.description)
        req = await request_decision(
            self.context.run_id,
            node_id=node.node_id,
            order=node.order,
            action=node.action,
            description=node.description,
            timeout_s=float(getattr(settings, "harness_approval_timeout_s", 600)),
            case_id=self.context.case_id,
            case_name=self.context.case_name,
            project_id=self.context.project_id,
            stop_check=lambda: self._stopped,
        )
        self.context.status = "RUNNING"
        if req.status == "approved":
            self.trace.record("approval_granted", node_id=node.node_id, order=node.order,
                              decided_by=req.decided_by, comment=req.comment)
            clear(self.context.run_id)
            return True, ""
        reason = {
            "timeout": "审批超时",
            "stopped": "审批等待时被停止",
        }.get(req.status, "审批被拒绝")
        self.trace.record("approval_rejected", node_id=node.node_id, order=node.order,
                          status=req.status, decided_by=req.decided_by, comment=req.comment)
        clear(self.context.run_id)
        return False, reason

    async def _replay_goto(self, tools: ToolInvoker, cursor: int) -> None:
        """resume 时重放已完成的前置 goto，让新浏览器回到起始页面。"""
        for node in self.graph.nodes[:cursor]:
            if node.action in {"goto"}:
                result = await tools.invoke("goto", node)
                self.trace.record("replay_goto", order=node.order, ok=result.ok, error=result.error)

    async def run(self, *, resume: bool = False) -> dict[str, Any]:
        from playwright.async_api import async_playwright

        self.context.status = "RUNNING"
        self.context.started_at = self.context.started_at or _now_iso()
        save_checkpoint(self.artifacts_dir, self.context, self.graph)
        self.trace.record("run_started", resume=resume, case_id=self.context.case_id, steps_total=len(self.graph))
        started = time.monotonic()
        browser = None
        try:
            async with async_playwright() as pw:
                browser = await getattr(pw, self.context.browser or "chromium").launch(headless=self.context.headless)
                ctx = await browser.new_context()
                if self.context.cookies:
                    try:
                        await ctx.add_cookies(self.context.cookies)
                    except Exception as exc:  # noqa: BLE001
                        self.trace.record("warning", message=f"注入 cookies 失败: {exc}")
                page = await ctx.new_page()
                tools = ToolInvoker(page, self.context, self.trace)

                cursor = self.graph.cursor if resume else 0
                if resume and cursor > 0:
                    self.trace.record("resume_from", cursor=cursor)
                    await self._replay_goto(tools, cursor)
                elif self.context.base_url:
                    try:
                        await page.goto(self.context.base_url, wait_until="domcontentloaded", timeout=30000)
                        self.trace.record("observation", kind="open_base_url", url=self.context.base_url)
                    except Exception as exc:  # noqa: BLE001
                        self.trace.record("warning", message=f"打开环境失败: {exc}")

                for node in self.graph.nodes[cursor:]:
                    policy_error = self._policy_error(started)
                    if policy_error:
                        self.context.status = "STOPPED"
                        self.context.error = policy_error
                        self.trace.record("run_stopped", reason=policy_error, cursor=self.graph.cursor)
                        break
                    if node.status in {"DONE", "SKIPPED"}:
                        continue
                    node.status = "RUNNING"
                    node.started_at = time.monotonic()
                    self.trace.record("step_start", node_id=node.node_id, order=node.order,
                                      action=node.action, description=node.description)
                    if not node.supported:
                        node.status = "FAILED"
                        node.error = f"不支持的动作: {node.action}"
                        self.context.status = "FAILED"
                        self.context.error = node.error
                        self.trace.record("step_failed", node_id=node.node_id, order=node.order,
                                          action=node.action, error=node.error)
                        break

                    if self._requires_approval(node):
                        approved, reason = await self._wait_approval(node)
                        if not approved:
                            node.status = "SKIPPED"
                            node.error = reason
                            node.duration = round(time.monotonic() - (node.started_at or time.monotonic()), 3)
                            self.context.status = "STOPPED"
                            self.context.error = reason
                            self.trace.record("run_stopped", reason=reason, cursor=self.graph.cursor)
                            save_checkpoint(self.artifacts_dir, self.context, self.graph)
                            break

                    max_retries = 1 if node.action in {"click", "double_click", "right_click",
                                                       "fill", "select", "hover", "assert_text",
                                                       "assert_visible"} else 0
                    result = None
                    for attempt in range(max_retries + 1):
                        node.attempts = attempt + 1
                        result = await tools.invoke(node.action, node)
                        if result.ok:
                            break
                        self.trace.record("tool_call", node_id=node.node_id, order=node.order,
                                          action=node.action, attempt=node.attempts,
                                          ok=False, error=result.error, data=result.data,
                                          evidence=result.evidence)
                        if attempt < max_retries:
                            healed = None
                            if node.params.get("element_id"):
                                try:
                                    from core.harness.heal import heal_node_with_page

                                    healed = await heal_node_with_page(page, node)
                                except Exception:  # noqa: BLE001
                                    logger.debug("harness 自愈失败 node=%s", node.node_id, exc_info=True)
                            if healed:
                                self.trace.record("heal", node_id=node.node_id, order=node.order,
                                                  element_id=healed.get("element_id"),
                                                  source=healed.get("source"),
                                                  healed=healed.get("healed"),
                                                  candidate=healed.get("candidate"))
                            await asyncio.sleep(0.3)

                    node.duration = round(time.monotonic() - (node.started_at or time.monotonic()), 3)
                    if result and result.ok:
                        node.status = "DONE"
                        node.error = None
                        node.evidence = list(result.evidence or [])
                        self.context.cursor = max(self.context.cursor, node.order)
                        self.context.steps_done = self.graph.cursor
                        self.trace.record("step_end", node_id=node.node_id, order=node.order,
                                          action=node.action, ok=True, duration=node.duration,
                                          data=result.data, evidence=result.evidence)
                    else:
                        error = (result.error if result else "工具执行未返回结果") or "未知错误"
                        evidence = list(result.evidence) if result else []
                        shot = await tools.screenshot(node)
                        if shot:
                            evidence.append(shot)
                        node.status = "FAILED"
                        node.error = error
                        node.evidence = evidence
                        self.context.status = "FAILED"
                        self.context.error = f"步骤 {node.order} 失败: {error}"
                        self.trace.record("step_failed", node_id=node.node_id, order=node.order,
                                          action=node.action, ok=False, duration=node.duration,
                                          error=error, evidence=evidence,
                                          data=(result.data if result else {}))
                        save_checkpoint(self.artifacts_dir, self.context, self.graph)
                        break
                    save_checkpoint(self.artifacts_dir, self.context, self.graph)

                if self.context.status == "RUNNING":
                    final_shot = await tools.screenshot(None)
                    self.context.status = "FINISHED"
                    self.context.finished_at = _now_iso()
                    self.trace.record("run_finished", status="FINISHED", steps_done=self.graph.cursor,
                                      steps_total=len(self.graph), evidence=[final_shot] if final_shot else [])
        except Exception as exc:  # noqa: BLE001
            logger.exception("harness 执行异常 run_id=%s", self.context.run_id)
            self.context.status = "FAILED"
            self.context.error = str(exc)
            self.context.finished_at = _now_iso()
            self.trace.record("run_failed", error=str(exc))
        finally:
            try:
                if browser is not None:
                    await browser.close()
            except Exception:  # noqa: BLE001
                pass
            save_checkpoint(self.artifacts_dir, self.context, self.graph)
            summary = self.summary()
            try:
                (self.artifacts_dir / "summary.json").write_text(
                    json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass
        return self.summary()

    def summary(self) -> dict[str, Any]:
        return {
            "context": self.context.to_dict(),
            "nodes": [n.to_dict() for n in self.graph.nodes],
            "steps_done": self.graph.cursor,
            "steps_total": len(self.graph),
            "trace_path": str(Path(self.context.artifacts_dir) / "trace.jsonl"),
            "artifacts_dir": self.context.artifacts_dir,
        }
