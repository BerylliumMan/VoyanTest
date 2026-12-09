# app/services/locator_heal.py
"""081 元素库失败自愈：LLM 生成候选 → 真实页面验证唯一/可见 → 写回元素库。

只在执行期调用（ToolRegistry 动作解析失败时）。写回策略：
- 新定位成为主定位（locator_type/locator_value）；
- 旧主定位保留在候选链中作为 fallback；
- 新候选放链首，去重后最多 MAX_CHAIN 条；
- 成功返回可用的临时选择器，调用方在同一个动作上重试一次。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Awaitable, Callable

from core.element_resolver import clear_resolved, resolve_candidates
from core.locator_chain import (
    MAX_CHAIN,
    candidate_to_python,
    normalize_candidate,
    normalize_chain,
    parse_locator,
)

logger = logging.getLogger("app.locator_heal")

Caller = Callable[[str, dict], Awaitable[dict]]

_HEAL_SYSTEM = """你是 UI 自动化定位修复专家。根据 ARIA 快照和失败的旧定位，给出 1-3 个新的元素定位候选。
只输出 JSON：{"candidates":[{"type":"role|text|testid|placeholder|label|css|xpath","value":"...","role":"button","name":"...","reason":"..."}]}
规则：
1. role 候选必须带 role；有可访问名时带 name（按钮文字/输入框 label/placeholder 的可见名称）；
2. 不要输出 .first/.nth 等掩盖多匹配的写法；
3. 优先语义定位（role+name、label、testid），其次 placeholder/text，最后才 CSS/XPath；
4. 只在确实无法从快照判断时返回 {"candidates":[]}。"""


def _snapshot_text(result: Any) -> str:
    if not isinstance(result, dict):
        return ""
    for key in ("text", "snapshot", "content"):
        val = result.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


async def load_element_chain(element_id: int) -> dict[str, Any]:
    """读取元素库条目的主定位与候选链。失败返回空结构。"""
    try:
        from app import db_models
        from app.database import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            el = await db.get(db_models.UiElement, int(element_id))
            if el is None:
                return {"ok": False, "error": "element_not_found"}
            primary = parse_locator(el.locator_value, locator_type=el.locator_type) or {}
            chain = normalize_chain(el.locator_chain or [], primary=primary or None)
            return {
                "ok": True,
                "id": el.id,
                "name": el.name,
                "primary": primary,
                "chain": chain,
                "project_id": el.project_id,
            }
    except Exception:  # noqa: BLE001
        logger.debug("加载元素库条目失败 element_id=%s", element_id, exc_info=True)
        return {"ok": False, "error": "load_failed"}


def _candidate_from_llm(raw: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    t = str(raw.get("type") or "").strip().lower()
    if t == "test_id":
        t = "testid"
    if t == "role":
        role = str(raw.get("role") or "").strip()
        name = str(raw.get("name") or raw.get("value") or "").strip()
        if role and "::" in role and not name:
            role, _, name = role.partition("::")
        return normalize_candidate({"type": "role", "role": role, "name": name})
    val = str(raw.get("value") or raw.get("name") or "").strip()
    if t in ("text", "testid", "placeholder", "label", "css", "xpath") and val:
        return normalize_candidate({"type": t, "value": val})
    return parse_locator(val, strict=False) if val else None


async def _llm_candidates(
    caller: Caller,
    *,
    intent: str,
    old_chain: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    try:
        from app.services.llm_json import call_json

        snap = await caller("browser_snapshot", {})
        snapshot = _snapshot_text(snap)
        if not snapshot:
            return []
        payload = {
            "target": intent[:300],
            "failed_locators": [
                {"type": c.get("type"), "value": c.get("value"), "role": c.get("role"),
                 "name": c.get("name")}
                for c in old_chain[:MAX_CHAIN]
            ],
            "snapshot": snapshot[:6000],
        }
        data = await call_json(
            _HEAL_SYSTEM,
            json.dumps(payload, ensure_ascii=False),
            agent_type="execution",
            timeout_s=25,
            max_chars=12000,
        )
        raws = data.get("candidates") if isinstance(data, dict) else None
        out: list[dict[str, Any]] = []
        for raw in (raws or [])[:3]:
            cand = _candidate_from_llm(raw)
            if cand:
                out.append(cand)
        return out
    except Exception:  # noqa: BLE001
        logger.debug("定位自愈 LLM 候选生成失败", exc_info=True)
        return []


async def suggest_candidates(
    snapshot: str,
    *,
    intent: str = "",
    old_chain: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """基于页面快照生成 1-3 个定位候选（供 harness 等非 MCP 调用方复用）。"""
    try:
        from app.services.llm_json import call_json

        snapshot = (snapshot or "").strip()
        if not snapshot:
            return []
        payload = {
            "target": (intent or "")[:300],
            "failed_locators": [
                {"type": c.get("type"), "value": c.get("value"), "role": c.get("role"),
                 "name": c.get("name")}
                for c in (old_chain or [])[:MAX_CHAIN]
            ],
            "snapshot": snapshot[:6000],
        }
        data = await call_json(
            _HEAL_SYSTEM,
            json.dumps(payload, ensure_ascii=False),
            agent_type="execution",
            timeout_s=25,
            max_chars=12000,
        )
        raws = data.get("candidates") if isinstance(data, dict) else None
        out: list[dict[str, Any]] = []
        for raw in (raws or [])[:3]:
            cand = _candidate_from_llm(raw)
            if cand:
                out.append(cand)
        return out
    except Exception:  # noqa: BLE001
        logger.debug("定位候选生成失败", exc_info=True)
        return []


async def writeback_candidate(
    element_id: int,
    candidate: dict[str, Any],
    old_chain: list[dict[str, Any]] | None = None,
) -> bool:
    """把验证通过的新候选写回元素库（新候选主定位、旧链降级）。"""
    return await _writeback(element_id, candidate, old_chain or [])


async def _writeback(element_id: int, candidate: dict[str, Any], old_chain: list[dict[str, Any]]) -> bool:
    try:
        from app import db_models
        from app.database import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            el = await db.get(db_models.UiElement, int(element_id))
            if el is None:
                return False
            marked = {**candidate, "source": "ai_heal",
                      "healed_at": datetime.now().isoformat(timespec="seconds")}
            new_chain = normalize_chain([marked] + list(old_chain or []))
            el.locator_type = str(candidate.get("type") or "css")
            el.locator_value = (candidate_to_python(candidate) or "").replace("page.", "", 1)
            el.locator_chain = new_chain
            await db.commit()
            logger.info("元素库自愈写回 element_id=%s new=%s", element_id, el.locator_value)
            return True
    except Exception:  # noqa: BLE001
        logger.warning("元素库自愈写回失败 element_id=%s", element_id, exc_info=True)
        return False


async def heal_element_binding(
    caller: Caller,
    *,
    element_id: int,
    intent: str = "",
    chain: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """元素定位失败时自愈：链探测→LLM 候选→真实验证→写回。

    返回 ``{"ok": bool, "selector": str|None, "candidate": dict|None, "healed": bool, "error": str|None}``。
    """
    from app.config import get_settings

    if not bool(getattr(get_settings(), "locator_auto_heal_enabled", True)):
        return {"ok": False, "selector": None, "candidate": None,
                "healed": False, "error": "auto_heal_disabled"}

    loaded = await load_element_chain(element_id)
    if not loaded.get("ok"):
        return {"ok": False, "selector": None, "candidate": None,
                "healed": False, "error": loaded.get("error") or "load_failed"}
    old_chain = normalize_chain(chain or loaded.get("chain") or [])
    intent = (intent or str(loaded.get("name") or "")).strip()

    # 1) 先重试现有候选链（页面状态可能已变化）
    probe = await resolve_candidates(caller, old_chain)
    if probe.get("ok"):
        return {"ok": True, "selector": probe["selector"],
                "candidate": probe.get("candidate"), "healed": False, "error": None}

    # 2) LLM 新候选，逐个真实页面验证（count==1 且可见）
    for cand in await _llm_candidates(caller, intent=intent, old_chain=old_chain):
        one = await resolve_candidates(caller, [cand])
        if not one.get("ok"):
            continue
        await clear_resolved(caller)
        healed = await _writeback(element_id, cand, old_chain)
        # 重新解析一次，确保返回的 selector 是稳定可用的临时标记
        final = await resolve_candidates(caller, [cand])
        return {
            "ok": bool(final.get("ok")),
            "selector": final.get("selector") if final.get("ok") else one.get("selector"),
            "candidate": cand,
            "healed": True,
            "writeback": healed,
            "error": None,
        }

    return {"ok": False, "selector": None, "candidate": None,
            "healed": False, "error": "heal_no_candidate"}
