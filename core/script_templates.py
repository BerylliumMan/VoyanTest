# core/script_templates.py
"""Generic Playwright async snippets from journal.replay (no project UI templates)."""
from __future__ import annotations

import ast
import json
import re
from typing import Any

from core.goal_agent_loop import is_close_messages_checklist_step
from core.replay_resolve import (
    build_replay_from_step,
    clean_target_name,
    press_key_for_step,
)

# Playwright auto-waits on actions; set_default_timeout is the global budget.
# Do NOT emit wait_for / wait_for_timeout (explicit waits).
DEFAULT_ACTION_TIMEOUT_MS = 30_000
DEFAULT_NAVIGATION_TIMEOUT_MS = 60_000

_SAFE_LOCATOR_METHODS = {
    "get_by_role", "get_by_text", "get_by_test_id", "get_by_placeholder",
    "get_by_label", "get_by_alt_text", "get_by_title", "locator",
    "first", "last", "nth", "filter",
}


def _is_safe_locator_expr(expr: str) -> bool:
    """080：元素链表达式必须是 page.<白名单方法>(常量...) 形式，禁止任意代码。"""
    text = str(expr or "").strip()
    if not text.startswith("page."):
        return False
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        return False

    def _ok(node) -> bool:
        if isinstance(node, ast.Name):
            return node.id == "page"
        if isinstance(node, ast.Constant):
            return True
        if isinstance(node, (ast.List, ast.Tuple)):
            return all(_ok(x) for x in node.elts)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return _ok(node.operand)
        if isinstance(node, ast.Attribute):
            return (
                node.attr in _SAFE_LOCATOR_METHODS
                and not node.attr.startswith("_")
                and _ok(node.value)
            )
        if isinstance(node, ast.Call):
            func = node.func
            return (
                isinstance(func, ast.Attribute)
                and func.attr in _SAFE_LOCATOR_METHODS
                and not func.attr.startswith("_")
                and _ok(func.value)
                and all(_ok(a) for a in node.args)
                and all(kw.arg and _ok(kw.value) for kw in node.keywords)
            )
        return False

    return _ok(tree.body)


def _esc(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def _emit_default_timeouts() -> list[str]:
    return [
        f"    page.set_default_timeout({DEFAULT_ACTION_TIMEOUT_MS})",
        f"    page.set_default_navigation_timeout({DEFAULT_NAVIGATION_TIMEOUT_MS})",
        "",
    ]


def _step_meta(step: dict[str, Any], i: int) -> tuple[int, str, dict[str, Any]]:
    order = int(step.get("step_order") or step.get("step_number") or i + 1)
    desc = str(step.get("description") or step.get("original_description") or "").strip()
    st = step.get("structured_step") if isinstance(step.get("structured_step"), dict) else {}
    return order, desc, st


def _normalize_locator(loc: str | None) -> str | None:
    if not loc or not isinstance(loc, str):
        return None
    s = loc.strip()
    if s.startswith("page."):
        s = s[5:].strip()
    return s or None


def _strict_locator_mode() -> bool:
    """078/079：读配置；异常时按严格模式处理。"""
    try:
        from app.config import get_settings as _get_settings

        return bool(getattr(_get_settings(), "strict_locator_enabled", True))
    except Exception:  # pragma: no cover
        return True


def _emit_locator_action(
    locator: str,
    *,
    kind: str,
    value: str | None = None,
) -> list[str]:
    """Emit click/fill/press_sequentially against a codegen locator expression."""
    loc = _normalize_locator(locator)
    if not loc:
        return []
    # 078：严格模式下保留语义 locator 的 strict 行为，不追加 .first
    strict = _strict_locator_mode()
    already_chained = re.search(r"\.(first|nth\(|last)(\(|$)", loc)
    if strict or already_chained:
        expr = f"page.{loc}"
    else:
        expr = f"page.{loc}.first"
    lines: list[str] = []
    if kind == "fill":
        lines.append(f"    await {expr}.fill({_esc(value or '')})")
    elif kind == "press_sequentially":
        lines.append(f"    await {expr}.click()")
        lines.append(f"    await {expr}.fill('')")
        lines.append(f"    await {expr}.press_sequentially({_esc(value or '')}, delay=80)")
    else:
        lines.append(f"    await {expr}.click()")
    lines.append("")
    return lines



def _emit_chain_action(exprs: list[str], *, kind: str, value: str | None = None) -> list[str]:
    """080：定位链逐候选短探测（唯一且可见才采用），全部失败回退第一个候选。"""
    if not exprs:
        return []
    lines = [
        f"    _vt_chain = {json.dumps(exprs, ensure_ascii=False)}",
        "    _vt_loc = None",
        "    for _vt_spec in _vt_chain:",
        "        try:",
        "            _vt_cand = eval(_vt_spec, {'page': page})",
        "            if await _vt_cand.count() == 1 and await _vt_cand.first.is_visible():",
        "                _vt_loc = _vt_cand",
        "                break",
        "        except Exception:",
        "            continue",
        "    if _vt_loc is None:",
        "        _vt_loc = eval(_vt_chain[0], {'page': page})",
    ]
    if kind == "fill":
        lines.append(f"    await _vt_loc.fill({_esc(value or '')})")
    elif kind == "press_sequentially":
        lines.append("    await _vt_loc.click()")
        lines.append("    await _vt_loc.fill('')")
        lines.append(f"    await _vt_loc.press_sequentially({_esc(value or '')}, delay=80)")
    else:
        lines.append("    await _vt_loc.click()")
    lines.append("")
    return lines

def _emit_fill_placeholder(placeholder: str, value: str) -> list[str]:
    return [
        f"    await page.get_by_placeholder({_esc(placeholder)}).fill({_esc(value)})",
        "",
    ]


def _emit_click_placeholder(placeholder: str) -> list[str]:
    lines = [
        f"    await page.get_by_placeholder({_esc(placeholder)}).click()",
    ]
    # Unit/org picker loads options async. Type-ahead before the list exists is
    # ignored after load — wait for at least one treeitem to be attached first
    # (Playwright expect auto-wait; not sleep / wait_for_timeout).
    if re.search(r"选择单位|选择组织|请选择", placeholder or ""):
        lines.append(
            "    await expect(page.get_by_role('treeitem').first).to_be_attached()"
        )
    lines.append("")
    return lines


def _emit_filter_press(placeholder: str, value: str) -> list[str]:
    """Type into a dropdown filter after the option list is ready."""
    suffix = "" if _strict_locator_mode() else ".last"
    return [
        f"    filt = page.get_by_placeholder({_esc(placeholder)}).filter(visible=True){suffix}",
        "    await filt.click()",
        "    await filt.fill('')",
        f"    await filt.press_sequentially({_esc(value)}, delay=80)",
        "",
    ]


def _emit_click_text(text: str, role: str = "") -> list[str]:
    """文本点击发射器：有 target_role 用角色定位（treeitem/option 等列表项或 button/link），
    无角色线索退回 get_by_text —— 不再把 treeitem 当万能默认（会点不中普通按钮）。"""
    r = (role or "").strip().lower()
    strict = _strict_locator_mode()
    if r in ("button", "link", "menuitem", "option", "treeitem", "listitem", "tab"):
        suffix = "" if strict else ".first"
        return [
            f"    await page.get_by_role({_esc(r)}, name={_esc(text)}).filter(visible=True){suffix}.click()",
            "",
        ]
    suffix = "" if strict else ".first"
    return [
        f"    await page.get_by_text({_esc(text)}, exact=True){suffix}.click()",
        "",
    ]


def _emit_click_button(name: str) -> list[str]:
    suffix = "" if _strict_locator_mode() else ".first"
    return [
        f"    await page.get_by_role('button', name={_esc(name)}){suffix}.click()",
        "",
    ]


def _emit_press_key(key: str) -> list[str]:
    return [
        f'    await page.keyboard.press("{key}")',
        "",
    ]


def _emit_close_overlays() -> list[str]:
    """Close visible dialogs/notifications via role-based close controls.

    Framework-agnostic: scope to the dialog container, then click the
    accessible close control. Real clicks only; no target is a failure.
    """
    return [
        "    # Close visible dialogs / notifications; no target is a real failure",
        "    closed_count = 0",
        "    _close_name = re.compile(r'^(关闭|Close|X|×)$', re.I)",
        "    for _ in range(5):",
        "        boxes = page.locator(",
        "            '[role=\"dialog\"]:visible, [role=\"alertdialog\"]:visible,'",
        "            ' .el-dialog__wrapper:visible, .ant-modal-root:visible,'",
        "            ' .el-message-box__wrapper:visible'",
        "        )",
        "        if await boxes.count() == 0:",
        "            break",
        "        box = boxes.first",
        "        btn = box.get_by_role('button', name=_close_name)",
        "        if await btn.count() == 0:",
        "            btn = box.locator(",
        "                '[aria-label=\"Close\"], [aria-label=\"关闭\"],'",
        "                ' .el-dialog__headerbtn, .ant-modal-close'",
        "            )",
        "        if await btn.count() == 0:",
        "            raise RuntimeError('visible dialog has no close button')",
        "        try:",
        "            await btn.first.click(timeout=3000)",
        "            closed_count += 1",
        "        except Exception as exc:",
        "            raise RuntimeError(f'close dialog failed: {exc}') from exc",
        "    for _sel in (",
        "        '.el-notification:visible .el-notification__closeBtn',",
        "        '.ant-notification-notice-close',",
        "        '[role=\"status\"] [aria-label=\"Close\"]',",
        "        '[role=\"alert\"] [aria-label=\"Close\"]',",
        "        '[role=\"alert\"] [aria-label=\"关闭\"]',",
        "    ):",
        "        for _ in range(5):",
        "            nbtn = page.locator(_sel)",
        "            if await nbtn.count() == 0:",
        "                break",
        "            try:",
        "                await nbtn.first.click(timeout=2000)",
        "                closed_count += 1",
        "            except Exception as exc:",
        "                raise RuntimeError(",
        "                    f'close notification failed: {exc}'",
        "                ) from exc",
        "    if closed_count == 0:",
        "        raise RuntimeError('no visible dialog or notification to close')",
        "",
    ]


def _emit_goto(url: str) -> list[str]:
    return [
        f"    await page.goto({_esc(url)}, wait_until='domcontentloaded')",
        "",
    ]


def _action_kind(strategy: str, st: dict[str, Any], desc: str) -> str:
    if strategy in ("fill_placeholder", "fill_filter_press"):
        return "press_sequentially" if strategy == "fill_filter_press" else "fill"
    if st.get("action") == "fill" or re.search(r"输入|填写|fill", desc):
        if re.search(r"筛选|关键词", desc):
            return "press_sequentially"
        return "fill"
    return "click"


def try_build_templated_script(
    *,
    case_id: int,
    steps: list[dict[str, Any]] | None,
    base_url: str | None = None,
    journal: list[dict[str, Any]] | None = None,
) -> str | None:
    """Build async Playwright script from per-step replay locators.

    Returns None if any checklist step cannot be expressed (falls back to LLM).
    """
    steps = list(steps or [])
    if not steps:
        return None

    lines: list[str] = [
        "import re",
        "from playwright.async_api import expect",
        "",
        f"async def test_case_{int(case_id)}(page) -> None:",
    ]
    lines.extend(_emit_default_timeouts())

    base = (base_url or "").strip()
    # Login pages often live at site origin; /xtmh is post-login app path.
    nav = base
    if base:
        blob0 = " ".join(
            str(s.get("description") or "")
            + " "
            + str((s.get("structured_step") or {}).get("target_name") or "")
            for s in steps[:3]
        )
        if re.search(r"请选择单位|请输入用户名|请输入密码", blob0):
            m = re.match(r"(https?://[^/]+)/?", base)
            if m:
                nav = m.group(1) + "/"
    emitted_goto = False
    if nav:
        lines.extend(_emit_goto(nav))
        emitted_goto = True

    replay_by_order: dict[int, dict[str, Any]] = {}
    for e in journal or []:
        idx = e.get("checklist_index")
        if idx is None or not e.get("success"):
            continue
        rp = e.get("replay")
        if isinstance(rp, dict) and (rp.get("strategy") or rp.get("playwright_locator")):
            replay_by_order[int(idx)] = rp

    covered_orders: set[int] = set()
    unknown = False

    for i, step in enumerate(steps):
        order, desc, st = _step_meta(step, i)
        if order in covered_orders:
            continue

        rp = replay_by_order.get(order) or build_replay_from_step(
            step, action="", selector=None, value=None
        )
        strategy = (rp.get("strategy") or "").strip()
        loc = _normalize_locator(rp.get("playwright_locator"))

        if strategy == "goto":
            url = rp.get("value") or base
            if url and not (
                emitted_goto and base and str(url).rstrip("/") == base.rstrip("/")
            ):
                if emitted_goto and base and "xtmh" in str(url) and "xtmh" in base:
                    covered_orders.add(order)
                    continue
                lines.extend(_emit_goto(str(url)))
                emitted_goto = True
            covered_orders.add(order)
            continue

        if strategy == "press_key":
            key = rp.get("value") or press_key_for_step(step)
            if not key:
                unknown = True
                break
            lines.extend(_emit_press_key(str(key)))
            covered_orders.add(order)
            continue

        if strategy == "close_overlays" or is_close_messages_checklist_step(desc):
            lines.extend(_emit_close_overlays())
            covered_orders.add(order)
            continue

        kind = _action_kind(strategy, st, desc)
        val = rp.get("value")
        if val is None and st.get("value") is not None:
            val = st.get("value")
        if kind in ("fill", "press_sequentially") and val is None:
            unknown = True
            break

        # 080：元素库候选链
        if strategy == "codegen_chain":
            chain_exprs = [e for e in (rp.get("locator_chain") or []) if isinstance(e, str)]
            if len(chain_exprs) < 2 or not all(_is_safe_locator_expr(e) for e in chain_exprs):
                unknown = True
                break
            lines.extend(_emit_chain_action(chain_exprs, kind=kind,
                                            value=None if kind == "click" else str(val)))
            covered_orders.add(order)
            continue

        if loc:
            lines.extend(
                _emit_locator_action(loc, kind=kind, value=None if kind == "click" else str(val))
            )
            if strategy == "click_role" and re.search(
                r"登录", str(rp.get("name") or rp.get("exact_text") or "")
            ):
                if base and "xtmh" in base:
                    lines.append(
                        "    await expect(page).to_have_url(re.compile(r'.*xtmh.*'))"
                    )
                lines.append("")
            covered_orders.add(order)
            continue

        # Fallback without codegen locator (generic get_by_*)
        if strategy in ("fill_placeholder", "fill_filter_press"):
            ph = clean_target_name(rp.get("placeholder") or st.get("target_name"))
            if not ph or val is None:
                unknown = True
                break
            if strategy == "fill_filter_press":
                lines.extend(_emit_filter_press(str(ph), str(val)))
            else:
                lines.extend(_emit_fill_placeholder(str(ph), str(val)))
            covered_orders.add(order)
            continue

        if strategy == "click_placeholder":
            ph = clean_target_name(rp.get("placeholder") or st.get("target_name"))
            if not ph:
                unknown = True
                break
            lines.extend(_emit_click_placeholder(str(ph)))
            covered_orders.add(order)
            continue

        if strategy == "click_role":
            name = rp.get("name") or rp.get("exact_text")
            if not name:
                unknown = True
                break
            lines.extend(_emit_click_button(str(name)))
            if re.search(r"登录", str(name)):
                if base and "xtmh" in base:
                    lines.append(
                        "    await expect(page).to_have_url(re.compile(r'.*xtmh.*'))"
                    )
                lines.append("")
            covered_orders.add(order)
            continue

        if strategy == "click_text":
            text = clean_target_name(rp.get("exact_text") or rp.get("value"))
            if not text:
                unknown = True
                break
            lines.extend(_emit_click_text(str(text), role=str(st.get("target_role") or "")))
            covered_orders.add(order)
            continue

        if st.get("action") == "fill" and st.get("target_name") and st.get("value") is not None:
            lines.extend(
                _emit_fill_placeholder(clean_target_name(st["target_name"]), str(st["value"]))
            )
            covered_orders.add(order)
            continue
        if st.get("action") == "click" and st.get("target_name"):
            tn = clean_target_name(st["target_name"])
            if re.search(r"登录|提交|确定", tn):
                lines.extend(_emit_click_button(tn))
            else:
                lines.extend(_emit_click_text(tn, role=str(st.get("target_role") or "")))
            covered_orders.add(order)
            continue

        unknown = True
        break

    all_orders = {
        int(s.get("step_order") or s.get("step_number") or i + 1)
        for i, s in enumerate(steps)
    }
    if unknown or covered_orders != all_orders:
        return None

    lines.append("    # done")
    lines.append("")
    return "\n".join(lines)
