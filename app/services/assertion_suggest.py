"""066：录制中断言候选建议（页面快照 + 最近事件 → LLM）。"""
from __future__ import annotations

import json
import logging

from app.config import get_settings

logger = logging.getLogger(__name__)

_PROMPT = """你是 Web 测试断言设计专家。根据页面快照和最近录制事件，给出最多 N 条可执行断言。
只输出 JSON 数组，每项：
{"assertion_type":"text"或"visible","expected":"期望文本/元素名称",
 "selector":"CSS 选择器，可为空","reason":"为什么断言这个","confidence":0到1}
要求：expected 必须来自快照或事件中真实存在的内容；不要编造；优先验证业务结果而非实现细节。
不要 markdown，不要解释。"""


def _event_brief(events: list) -> list[dict]:
    out = []
    for event in events[-20:]:
        data = event if isinstance(event, dict) else getattr(event, "__dict__", {})
        out.append({
            "type": str(data.get("event_type") or ""),
            "value": str(data.get("value") or "")[:200],
            "text": str(data.get("text") or "")[:200],
            "selector": str(data.get("selector") or "")[:300],
        })
    return out


async def suggest_assertions(events: list, snapshot_text: str, *, max_items: int | None = None) -> dict:
    settings = get_settings()
    limit = max(1, min(10, max_items or settings.assertion_suggest_max))
    from app.services.llm_json import LLMUnavailable, call_json

    payload = {
        "max_items": limit,
        "page_snapshot": (snapshot_text or "")[:12000],
        "recent_events": _event_brief(events),
    }
    try:
        data = await call_json(_PROMPT.replace("N", str(limit)), payload)
    except LLMUnavailable as exc:
        return {"suggestions": [], "engine": "rules", "warnings": [f"LLM 不可用：{exc}"]}

    suggestions = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        expected = str(item.get("expected") or "").strip()
        if not expected:
            continue
        kind = str(item.get("assertion_type") or "text").strip().lower()
        if kind not in ("text", "visible"):
            kind = "text"
        try:
            confidence = max(0.0, min(1.0, float(item.get("confidence", 0))))
        except (TypeError, ValueError):
            confidence = 0.0
        suggestions.append({
            "assertion_type": kind,
            "expected": expected[:200],
            "selector": str(item.get("selector") or "").strip()[:500] or None,
            "reason": str(item.get("reason") or "")[:300],
            "confidence": round(confidence, 3),
        })
        if len(suggestions) >= limit:
            break
    return {"suggestions": suggestions, "engine": "llm" if suggestions else "rules", "warnings": []}
