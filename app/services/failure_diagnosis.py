"""066：失败 run 的结构化 AI 诊断（只读，不修改用例/批次）。"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from app.services.failure_triage import load_report_steps

logger = logging.getLogger(__name__)

_PROMPT = """你是测试失败诊断专家。根据失败分类、原因、失败步骤和日志，输出 JSON：
{"category":"product_defect|test_issue|env|auth|data|locator|assertion|script|unknown",
 "summary":"一句话结论","root_cause":"根因分析","suggestions":["可执行建议"],
 "confidence":0到1,"needs_human":true/false}
只输出 JSON，不要 markdown。不要编造日志中不存在的证据。"""

_CATEGORIES = {
    "product_defect", "test_issue", "env", "auth", "data",
    "locator", "assertion", "script", "unknown",
}


def _failed_steps(run) -> list[dict]:
    steps = load_report_steps(getattr(run, "report_path", None)) or []
    out = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        bad = step.get("success") is False or str(step.get("status") or "").lower() in {
            "failed", "error", "failure",
        }
        if bad:
            out.append({
                "order": step.get("step_order"),
                "description": str(step.get("step_description") or step.get("description") or "")[:300],
                "error": str(step.get("error") or "")[:800],
                "action": step.get("action"),
                "target": step.get("target_name"),
            })
    return out[:10]


def _log_tail(run, limit: int = 6000) -> str:
    path = getattr(run, "log_path", None)
    if not path:
        return ""
    try:
        p = Path(path)
        if not p.is_absolute():
            p = Path.cwd() / p
        if not p.exists() or p.stat().st_size > 5_000_000:
            return ""
        return p.read_text(encoding="utf-8", errors="ignore")[-limit:]
    except OSError:
        return ""


def _fallback(run, reason: str) -> dict:
    kind = str(getattr(run, "failure_kind", "") or "unknown")
    category = kind if kind in _CATEGORIES else "unknown"
    return {
        "run_id": getattr(run, "id", None),
        "failure_kind": kind,
        "category": category,
        "summary": str(getattr(run, "failure_reason", "") or "执行失败")[:500],
        "root_cause": "未获得模型诊断，返回既有分类结果。",
        "suggestions": [],
        "confidence": 0.0,
        "needs_human": True,
        "source": "rules",
        "warnings": [reason] if reason else [],
    }


async def diagnose_run(run) -> dict:
    from app.services.llm_json import LLMUnavailable, call_json

    payload = {
        "case_id": getattr(run, "case_id", None),
        "display_name": getattr(run, "display_name", None),
        "failure_kind": getattr(run, "failure_kind", None),
        "failure_reason": str(getattr(run, "failure_reason", "") or "")[:2000],
        "failed_steps": _failed_steps(run),
        "log_tail": _log_tail(run),
        "screenshot": bool(getattr(run, "failure_screenshot", None)),
    }
    try:
        data = await call_json(_PROMPT, payload)
    except LLMUnavailable as exc:
        return _fallback(run, f"LLM 不可用：{exc}")
    if not isinstance(data, dict):
        return _fallback(run, "LLM 返回格式不正确")

    category = str(data.get("category") or "unknown").strip()
    if category not in _CATEGORIES:
        category = "unknown"
    suggestions = data.get("suggestions")
    if not isinstance(suggestions, list):
        suggestions = []
    try:
        confidence = max(0.0, min(1.0, float(data.get("confidence", 0))))
    except (TypeError, ValueError):
        confidence = 0.0
    return {
        "run_id": getattr(run, "id", None),
        "failure_kind": getattr(run, "failure_kind", None),
        "category": category,
        "summary": str(data.get("summary") or "")[:500],
        "root_cause": str(data.get("root_cause") or "")[:2000],
        "suggestions": [str(x)[:300] for x in suggestions[:8]],
        "confidence": round(confidence, 3),
        "needs_human": bool(data.get("needs_human", True)),
        "source": "llm",
        "warnings": [],
    }
