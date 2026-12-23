"""092 Agent Harness 上下文构建。

P0 采用「文本转录 + 最近步骤窗口」：
- system = profile prompt + 项目信息 + 工具说明
- user = 目标 + 历史步骤（最近 N 步）+ 当前要求
超过窗口时把早期步骤折叠为简短摘要，不做额外 LLM 调用。
"""

from __future__ import annotations

import json
from typing import Any

from core.agent_harness.config import DEFAULT_MAX_CONTEXT_STEPS


class ContextBuilder:
    def __init__(
        self,
        *,
        profile,
        goal: str,
        project: dict | None = None,
        tools: list[dict[str, Any]] | None = None,
        knowledge: list[dict[str, Any]] | None = None,
        max_steps: int = DEFAULT_MAX_CONTEXT_STEPS,
    ):
        self.profile = profile
        self.goal = goal
        self.project = project or {}
        self.tools = tools or []
        self.knowledge = knowledge or []
        self.max_steps = max(4, int(max_steps))
        self._steps: list[str] = []
        self._earlier: list[str] = []
        self.turn = 0

    def add_step(self, kind: str, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self._steps.append(f"[{kind}] {text}"[:4000])
        if len(self._steps) > self.max_steps:
            overflow = len(self._steps) - self.max_steps
            self._earlier.extend(self._steps[:overflow])
            self._steps = self._steps[overflow:]

    def add_user_message(self, text: str) -> None:
        self.add_step("用户", text)

    def _tool_help(self) -> str:
        lines = []
        for tool in self.tools:
            fn = tool.get("function") or {}
            name = fn.get("name") or tool.get("name") or ""
            desc = fn.get("description") or tool.get("description") or ""
            if name:
                lines.append(f"- {name}: {desc}")
        return "\n".join(lines)

    def _earlier_summary(self) -> str:
        if not self._earlier:
            return ""
        # 保留每个早期步骤的前 120 字，并限制总长度
        joined = " | ".join(s[:120] for s in self._earlier[-40:])
        return joined[:3000]

    def system_prompt(self) -> str:
        project_name = self.project.get("name") or ""
        project_id = self.project.get("id")
        project_line = f"当前项目：{project_name}（id={project_id}）\n" if project_id else "当前没有限定项目。\n"
        knowledge_block = ""
        if self.knowledge:
            lines = []
            for item in self.knowledge[:5]:
                title = str(item.get("title") or "经验").strip()
                content = str(item.get("content") or "").strip()
                if len(content) > 900:
                    content = content[:900] + "…"
                lines.append(f"- 【{title}】{content}")
            if lines:
                knowledge_block = "项目知识库（历史测试结论与经验，可作为参考，不要当成当前事实）：\n" + "\n".join(lines) + "\n\n"
        return (
            (self.profile.system_prompt or "你是一个测试执行 Agent。")
            + "\n\n"
            + project_line
            + knowledge_block
            + "可用工具：\n"
            + (self._tool_help() or "- 无")
        )

    def build(self) -> list[dict[str, Any]]:
        parts = [f"用户目标：{self.goal}"]
        if self._earlier_summary():
            parts.append(f"早期步骤摘要：{self._earlier_summary()}")
        if self._steps:
            parts.append("最近步骤：\n" + "\n".join(self._steps))
        parts.append(
            "请决定下一步：如果还需要操作，调用一个工具；如果目标已达成/无法继续，调用 finish 并给出中文总结。"
        )
        return [
            {"role": "system", "content": self.system_prompt()},
            {"role": "user", "content": "\n\n".join(parts)},
        ]

    def tool_result_text(self, name: str, result: Any, *, max_chars: int = 6000) -> str:
        try:
            text = json.dumps(result, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(result)
        if len(text) > max_chars:
            text = text[:max_chars] + f"...(截断 {len(text) - max_chars} 字)"
        return f"{name} => {text}"
