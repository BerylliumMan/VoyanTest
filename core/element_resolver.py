# core/element_resolver.py
"""081 元素库候选链 → 真实页面唯一可见元素解析。

设计目标：执行主路径（AgentRunner/ToolRegistry）在操作前，把元素库的候选链
（role/text/testid/placeholder/label/css/xpath）确定性地解析成一个当前页面上
**可见且唯一**的元素，返回临时 CSS 选择器 ``[data-vt-resolved="1"]`` 供 MCP 操作。
候选链按顺序探测，第一个唯一可见候选胜出；全部失败返回诊断信息。
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from core.locator_chain import normalize_chain

Caller = Callable[[str, dict], Awaitable[dict]]

RESOLVE_FN = r"""async () => {
  const cands = %s;
  const norm = (v, n) => String(v ?? "").trim().replace(/\s+/g, " ").slice(0, n || 200);
  const visible = (el) => {
    const s = window.getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s.display !== "none" && s.visibility !== "hidden" &&
      s.opacity !== "0" && (r.width > 0 || r.height > 0);
  };
  const accName = (el) => norm(
    el.getAttribute("aria-label") || el.getAttribute("title") ||
    (el.labels && el.labels[0] ? el.labels[0].innerText : "") ||
    el.innerText || el.textContent || (("value" in el) ? el.value : ""), 160);
  const textOf = (el) => norm(el.innerText || el.textContent || (("value" in el) ? el.value : ""), 200);
  const ROLE_SEL = {
    button: "button,[role=button]",
    link: "a,[role=link]",
    textbox: "input:not([type=checkbox]):not([type=radio]):not([type=submit]),textarea,[role=textbox]",
    checkbox: "input[type=checkbox],[role=checkbox]",
    radio: "input[type=radio],[role=radio]",
    combobox: "select,[role=combobox]",
    heading: "h1,h2,h3,h4,h5,h6,[role=heading]",
    img: "img,[role=img]",
    listitem: "li,[role=listitem]",
    tab: "[role=tab]",
    menuitem: "[role=menuitem]",
  };
  const match = (c) => {
    let els = [];
    const t = c.type;
    try {
      if (t === "css") els = [...document.querySelectorAll(c.value)];
      else if (t === "xpath") {
        const r = document.evaluate(c.value, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
        for (let i = 0; i < r.snapshotLength; i += 1) els.push(r.snapshotItem(i));
      } else if (t === "testid") {
        els = [...document.querySelectorAll('[data-testid="' + c.value + '"]')].concat(
          [...document.querySelectorAll('[data-test="' + c.value + '"]')]);
      } else if (t === "placeholder") {
        els = [...document.querySelectorAll('[placeholder="' + c.value + '"]')];
      } else if (t === "label") {
        els = [...document.querySelectorAll('[aria-label="' + c.value + '"]')];
        document.querySelectorAll("label").forEach((l) => {
          if (norm(l.innerText) === c.value && l.control) els.push(l.control);
        });
      } else if (t === "text") {
        const all = [...document.querySelectorAll("body *")];
        const hit = (el) => {
          const tx = textOf(el);
          return c.exact ? tx === c.value : tx.includes(c.value);
        };
        els = all.filter((el) => hit(el) && ![...el.children].some((ch) => hit(ch)));
      } else if (t === "role") {
        const sel = ROLE_SEL[c.role] || ('[role="' + c.role + '"]');
        els = [...document.querySelectorAll(sel)];
        if (c.name) {
          const want = norm(c.name);
          els = els.filter((el) => {
            const n = accName(el);
            return c.exact ? n === want : n.includes(want);
          });
        }
      }
    } catch (e) {
      return [];
    }
    return els.filter((el) => visible(el));
  };
  const trail = [];
  let lastTrail = [];
  for (let attempt = 0; attempt < 8; attempt += 1) {
    trail.length = 0;
    for (let i = 0; i < cands.length; i += 1) {
      const cand = cands[i];
      const els = match(cand);
      trail.push({ index: i, type: cand.type, count: els.length });
      if (els.length === 1) {
        const el = els[0];
        document.querySelectorAll('[data-vt-resolved="1"]').forEach((e) => e.removeAttribute("data-vt-resolved"));
        el.setAttribute("data-vt-resolved", "1");
        return JSON.stringify({
          ok: true, index: i, candidate: cand, count: 1,
          tag: (el.tagName || "").toLowerCase(), id: el.id || "",
          text: norm(el.innerText || el.value || "", 100),
        });
      }
    }
    lastTrail = trail.slice();
    await new Promise((r) => setTimeout(r, 250));
  }
  return JSON.stringify({ ok: false, count: 0, trail: lastTrail });
}
"""

RESOLVED_SELECTOR = '[data-vt-resolved="1"]'

_CLEAR_FN = r"""() => {
  document.querySelectorAll('[data-vt-resolved="1"]').forEach((e) => e.removeAttribute("data-vt-resolved"));
  return JSON.stringify({ok: true});
}"""


def _extract_json(raw: str) -> dict[str, Any]:
    """解析 MCP browser_evaluate 返回。

    MCP 结果格式：``### Result\n"<json string>"\n### Ran Playwright code``，
    结果本身是 JSON 字符串（双重编码），需要二次解码。
    """
    import json
    import re

    text = str(raw or "").strip()
    if "### Result" in text:
        text = text.split("### Result", 1)[1].split("###", 1)[0].strip()
    data: Any = None
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                data = json.loads(m.group(0))
            except Exception:  # noqa: BLE001
                data = None
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:  # noqa: BLE001
            data = None
    return data if isinstance(data, dict) else {}


async def resolve_candidates(
    caller: Caller,
    chain: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """按候选链在真实页面上解析唯一可见元素。

    返回 ``{"ok": bool, "selector": str|None, "index": int|None, "candidate": dict|None,
    "count": int, "trail": list, "text": str, "tag": str}``。
    """
    cands = normalize_chain(chain or [])
    if not cands:
        return {"ok": False, "selector": None, "index": None, "candidate": None,
                "count": 0, "trail": [], "error": "empty_chain"}
    import json as _json

    body = RESOLVE_FN % _json.dumps(cands, ensure_ascii=False)
    js = "async () => { const fn = " + body + "; return await fn(); }"
    try:
        r = await caller("browser_evaluate", {"function": js})
    except Exception:  # noqa: BLE001
        return {"ok": False, "selector": None, "index": None, "candidate": None,
                "count": 0, "trail": [], "error": "evaluate_failed"}
    if not isinstance(r, dict) or not r.get("success"):
        return {"ok": False, "selector": None, "index": None, "candidate": None,
                "count": 0, "trail": [], "error": "evaluate_failed"}
    _raw = str(r.get("text") or "")
    data = _extract_json(_raw)
    if not data.get("ok"):
        import logging as _lg
        _lg.getLogger(__name__).warning(
            "resolve_candidates 未命中: raw=%s cands=%s", _raw[:400], cands
        )
        return {"ok": False, "selector": None, "index": None, "candidate": None,
                "count": 0, "trail": data.get("trail") or [],
                "error": "no_unique_visible_element"}
    return {
        "ok": True,
        "selector": RESOLVED_SELECTOR,
        "index": int(data.get("index") or 0),
        "candidate": data.get("candidate") or {},
        "count": 1,
        "trail": data.get("trail") or [],
        "tag": data.get("tag") or "",
        "text": data.get("text") or "",
    }


async def clear_resolved(caller: Caller) -> None:
    """清理临时解析标记（失败/结束时调用，避免污染页面）。"""
    js = "() => { const fn = " + _CLEAR_FN + "; return fn(); }"
    try:
        await caller("browser_evaluate", {"function": js})
    except Exception:  # noqa: BLE001
        pass


def is_unique(res: dict[str, Any]) -> bool:
    return bool(res.get("ok")) and int(res.get("count") or 0) == 1
