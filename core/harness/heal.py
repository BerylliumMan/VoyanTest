"""084 Harness 失败自愈：元素库链探测 → LLM 候选 → 真实页面验证 → 写回。"""
from __future__ import annotations

import logging
from typing import Any, Optional

from core.harness.graph import HarnessNode
from core.locator_chain import candidate_to_python, chain_to_python, normalize_chain

logger = logging.getLogger(__name__)


async def probe_chain(page, chain: list[dict[str, Any]]) -> tuple[Any, dict[str, Any]] | None:
    """返回 (locator, candidate) 首个唯一可见候选；找不到返回 None。"""
    for i, expr in enumerate(chain_to_python(chain)[:8]):
        try:
            loc = eval(expr, {"page": page})  # noqa: S307
            if await loc.count() != 1:
                continue
            if await loc.first.is_visible():
                return loc, chain[i] if i < len(chain) else {}
        except Exception:  # noqa: BLE001
            continue
    # 直接对候选逐个探测，兜底表达式与候选顺序不一致的场景
    for cand in chain:
        expr = candidate_to_python(cand)
        if not expr:
            continue
        try:
            loc = eval(expr, {"page": page})  # noqa: S307
            if await loc.count() == 1 and await loc.first.is_visible():
                return loc, cand
        except Exception:  # noqa: BLE001
            continue
    return None


async def heal_node_with_page(page, node: HarnessNode, *, intent: str = "") -> Optional[dict[str, Any]]:
    """对带 element_id 的失败步骤做页面级自愈。成功时更新 node.params 的 locator_chain。"""
    params = node.params or {}
    try:
        element_id = int(params.get("element_id") or 0)
    except (TypeError, ValueError):
        element_id = 0
    if element_id <= 0:
        return None

    from app.services.locator_heal import (
        load_element_chain, suggest_candidates, writeback_candidate,
    )

    loaded = await load_element_chain(element_id)
    library_chain = normalize_chain((loaded.get("chain") or []) if loaded.get("ok") else [])
    step_chain = normalize_chain(params.get("locator_chain") or [])

    # 1) 元素库当前链优先（库为权威，可能已被 081 修复）
    for chain, source in ((library_chain, "element_library"), (step_chain, "step_chain")):
        if not chain:
            continue
        hit = await probe_chain(page, chain)
        if hit is not None:
            _, cand = hit
            params["locator_chain"] = normalize_chain([cand] + chain)
            return {"ok": True, "healed": False, "source": source, "candidate": cand,
                    "element_id": element_id}

    # 2) LLM 候选 + 真实页面验证唯一/可见
    try:
        snapshot = await page.content()
    except Exception:  # noqa: BLE001
        snapshot = ""
    if not snapshot:
        return None
    intent_text = str(intent or params.get("target_name") or node.description or "").strip()
    candidates = await suggest_candidates(snapshot[:8000], intent=intent_text,
                                          old_chain=library_chain or step_chain)
    for cand in candidates:
        hit = await probe_chain(page, [cand])
        if hit is None:
            continue
        written = await writeback_candidate(element_id, cand, library_chain or step_chain)
        params["locator_chain"] = normalize_chain([cand] + (library_chain or step_chain))
        logger.info("harness 自愈成功 element_id=%s candidate=%s writeback=%s", element_id, cand, written)
        return {"ok": True, "healed": True, "source": "ai_heal", "candidate": cand,
                "element_id": element_id, "writeback": written}
    return None
