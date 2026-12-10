from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from core.harness.context import RunContext

_ACTION_ALIAS = {
    "browser_navigate": "goto", "navigate": "goto",
    "browser_click": "click",
    "browser_type": "fill", "input": "fill", "type": "fill",
    "browser_press_key": "press_key", "press": "press_key",
    "browser_select_option": "select",
    "browser_hover": "hover",
    "browser_wait_for": "wait", "wait_for_timeout": "wait",
    "browser_take_screenshot": "screenshot",
    "assert": "assert_text",
}

SUPPORTED_ACTIONS = {
    "goto", "click", "double_click", "right_click", "fill", "press_key",
    "select", "hover", "wait", "assert_text", "assert_visible", "screenshot",
}


@dataclass
class HarnessNode:
    order: int
    action: str
    description: str = ""
    expected_result: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    status: str = "PENDING"  # PENDING/RUNNING/DONE/FAILED/SKIPPED
    error: str | None = None
    attempts: int = 0
    started_at: float | None = None
    duration: float | None = None
    evidence: list[str] = field(default_factory=list)
    requires_approval: bool = False

    @property
    def node_id(self) -> str:
        return f"step-{self.order}"

    @property
    def supported(self) -> bool:
        return self.action in SUPPORTED_ACTIONS

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id, "order": self.order, "action": self.action,
            "description": self.description, "expected_result": self.expected_result,
            "params": self.params, "status": self.status, "error": self.error,
            "attempts": self.attempts, "duration": self.duration,
            "evidence": self.evidence, "requires_approval": self.requires_approval,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HarnessNode":
        allowed = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in data.items() if k in allowed})


@dataclass
class StepGraph:
    nodes: list[HarnessNode] = field(default_factory=list)

    def __iter__(self):
        return iter(self.nodes)

    def __len__(self) -> int:
        return len(self.nodes)

    @property
    def cursor(self) -> int:
        """已完成步骤数（从 0 开始的下一个待执行索引）。"""
        done = 0
        for node in self.nodes:
            if node.status in {"DONE", "SKIPPED"}:
                done += 1
            else:
                break
        return done

    def reset_running(self) -> None:
        for node in self.nodes:
            if node.status == "RUNNING":
                node.status = "PENDING"
                node.error = None

    def to_dict(self) -> dict[str, Any]:
        return {"nodes": [n.to_dict() for n in self.nodes]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StepGraph":
        nodes = [HarnessNode.from_dict(x) for x in data.get("nodes", [])]
        nodes.sort(key=lambda n: n.order)
        return cls(nodes=nodes)


def _parse_structured(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return value if isinstance(value, dict) else {}
    return {}


def compile_case_steps(steps: list[dict[str, Any]]) -> StepGraph:
    """把用例步骤（debug_router 同构）编译为执行图。"""
    nodes: list[HarnessNode] = []
    for idx, step in enumerate(steps, start=1):
        structured = _parse_structured(step.get("structured_step"))
        action = str(structured.get("action") or step.get("action") or "").strip().lower()
        action = _ACTION_ALIAS.get(action, action)
        params = {
            "selector": structured.get("selector") or step.get("selector"),
            "value": structured.get("value"),
            "target_name": structured.get("target_name") or step.get("target_name"),
            "target_role": structured.get("target_role"),
            "element_id": structured.get("element_id"),
            "locator_chain": structured.get("locator_chain"),
            "playwright_locator": structured.get("playwright_locator"),
            "url": structured.get("url") or structured.get("href"),
        }
        nodes.append(HarnessNode(
            order=int(step.get("order") or idx),
            action=action or "unsupported",
            description=str(step.get("description") or structured.get("action") or ""),
            expected_result=str(step.get("expected_result") or ""),
            params={k: v for k, v in params.items() if v not in (None, "")},
            requires_approval=bool(structured.get("requires_approval")),
        ))
    nodes.sort(key=lambda n: n.order)
    return StepGraph(nodes=nodes)


def checkpoint_path(artifacts_dir: str | Path) -> Path:
    return Path(artifacts_dir) / "checkpoint.json"


def save_checkpoint(artifacts_dir: str | Path, context: RunContext, graph: StepGraph) -> None:
    path = checkpoint_path(artifacts_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "context": context.to_dict(),
        "graph": graph.to_dict(),
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_checkpoint(artifacts_dir: str | Path) -> Optional[tuple[RunContext, StepGraph]]:
    path = checkpoint_path(artifacts_dir)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return RunContext.from_dict(data.get("context", {})), StepGraph.from_dict(data.get("graph", {}))
    except Exception:  # noqa: BLE001
        return None
