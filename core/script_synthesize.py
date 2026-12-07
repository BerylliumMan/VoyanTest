# core/script_synthesize.py
"""LLM synthesis of Playwright Python from an NL-goal action journal."""
from __future__ import annotations

import ast
import json
import logging
import re
from typing import Any, Optional

from openai import AsyncOpenAI

from core.goal_agent_loop import (
    REPAIR_SYSTEM_PROMPT,
    is_close_messages_checklist_step,
    is_press_key_checklist_step,
    journal_entry_covers_checklist,
    parse_checklist_index,
)
from core.locator_candidates import is_ephemeral_locator_ref
from core.replay_resolve import clean_target_name
from core.script_templates import try_build_templated_script

logger = logging.getLogger(__name__)

_FENCE_RE = re.compile(r"^```(?:python)?\s*|\s*```$", re.I | re.M)

SYNTH_SYSTEM = """You write a durable Playwright async Python script from a successful browser action journal.

The script is replayed on the live app WITHOUT a model — every locator must be
deterministic. The CHECKLIST is the source of truth for WHAT to do. Prefer each
journal entry's ``replay`` field:
  - ``playwright_locator`` (codegen string, e.g. get_by_role("button", name="登录")) FIRST
  - then strategy / placeholder / exact_text / value
NEVER invent project-specific tree CSS (.treeSelect_div, .el-tree-node__label, …).
NEVER use ephemeral snapshot refs (e12, f5e21, probe_idx_N).
NEVER copy intermediate/failed journal values (typos, parent tree nodes).

Requirements:
1. Output ONLY Python source — no markdown fences, no commentary.
2. Define exactly: async def test_case_{case_id}(page) -> None:
   First lines inside the function MUST set global timeouts:
     page.set_default_timeout(30000)
     page.set_default_navigation_timeout(60000)
   Rely on Playwright auto-wait. NEVER use page.wait_for_timeout / locator.wait_for /
   explicit sleeps. After login you may use: await expect(page).to_have_url(...)
3. For each successful journal step with playwright_locator, emit:
   await page.<playwright_locator>.first.click() / .fill(value) / .press_sequentially(value)
   (strip a leading page. if present). Use checklist ``value`` for fills.
4. If playwright_locator is missing, use get_by_placeholder / get_by_role / get_by_text(exact=True).
5. 定位必须唯一。优先语义 locator（get_by_role + name/exact、get_by_label、get_by_testid、
   get_by_text(exact=True)）；仍可能多匹配时用 .filter(has_text=...) 或限定容器作用域。
   严格模式（默认）下禁止用 .first/.nth 掩盖多匹配：多匹配应让 Playwright strict 报错，
   由执行层输出“定位不唯一”诊断。
6. Filter/typeahead: AFTER opening a unit/org picker, first
   await expect(page.get_by_role('treeitem').first).to_be_attached()
   THEN type the filter — early keystrokes are ignored once the list loads.
   Prefer press_sequentially; select via get_by_role('treeitem', name=...).
7. Option clicks: get_by_role('treeitem', name=exact checklist text).
8. Close overlays: loop visible dialogs → footer 关闭 / header close; then notifications.
   NEVER click 消息铃铛 / 去查看.
9. page.goto(base_url) at start when base_url is provided.
10. Import re / expect only when used. NEVER use wait_for_timeout / locator.wait_for.
"""

# Bare get_by_*().action → insert .first before action (strict-mode safety net).
_GET_BY_FIRST_RE = re.compile(
    r"""(?P<loc>page\.get_by_(?:placeholder|role|text|label|title|alt_text)\([^;\n]*?\))"""
    r"""(?!\s*\.first)"""
    r"""(?P<trail>\s*\.\s*(?:click|fill|press|press_sequentially|type|check|uncheck|select_option|hover|focus|blur|wait_for)\s*\()""",
    re.I,
)


def _strip_fences(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:python)?\s*", "", t, flags=re.I)
        t = re.sub(r"\s*```$", "", t)
    return t.strip()


def ensure_expect_import(script: str) -> str:
    """Playwright 脚本用到 expect 时必须自带导入（回放 exec 的命名空间不含 expect）。"""
    if "expect(" not in script:
        return script
    if re.search(r"from\s+playwright(\.async_api)?\s+import[^\n]*\bexpect\b", script):
        return script
    return "from playwright.async_api import expect\n" + script


def _ensure_entrypoint(script: str, case_id: int) -> str:
    """Guarantee test_case_{id} exists; rename first test_case_* if needed."""
    name = f"test_case_{int(case_id)}"
    if re.search(rf"async\s+def\s+{re.escape(name)}\s*\(", script):
        return ensure_expect_import(script)
    m = re.search(r"async\s+def\s+(test_case_\w+)\s*\(", script)
    if m:
        return ensure_expect_import(script.replace(m.group(1), name, 1))
    # wrap body — last resort
    return (
        "from playwright.async_api import expect\n\n"
        f"async def {name}(page) -> None:\n"
        "    raise RuntimeError('synthesized script missing body')\n"
    )


def harden_locators_with_first(script: str) -> str:
    """Insert .first before actions on bare get_by_* locators.

    078：严格定位模式下不再兜底 .first——多匹配交给 Playwright strict mode
    失败并在客户端翻译为“定位不唯一”诊断，避免静默点错元素。
    """
    if not script:
        return script
    try:
        from app.config import get_settings

        if getattr(get_settings(), "strict_locator_enabled", True):
            return script
    except Exception:  # pragma: no cover - 配置导入异常时保守走严格
        return script
    return _GET_BY_FIRST_RE.sub(r"\g<loc>.first\g<trail>", script)


def _step_intent_text(step_rec: dict[str, Any] | None) -> str:
    """Authoritative intent for a checklist step (description + structured hints)."""
    if not step_rec:
        return ""
    desc = str(
        step_rec.get("description") or step_rec.get("original_description") or ""
    ).strip()
    st = step_rec.get("structured_step") if isinstance(step_rec.get("structured_step"), dict) else {}
    bits: list[str] = []
    if desc:
        bits.append(desc)
    if st.get("value") is not None and str(st.get("value")).strip():
        bits.append(f"value={st['value']}")
    if st.get("target_name"):
        bits.append(f"target_name={st['target_name']}")
    if st.get("selector"):
        bits.append(f"selector_hint={st['selector']}")
    return " | ".join(bits)


def _checklist_for_synth(steps: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, s in enumerate(steps or []):
        desc = str(
            s.get("description") or s.get("original_description") or ""
        ).strip()
        if not desc:
            continue
        out.append(
            {
                "order": int(s.get("step_order") or s.get("step_number") or i + 1),
                "description": desc,
                "intent": _step_intent_text(s),
            }
        )
    return out


def sanitize_journal_for_synth(
    journal: list[dict[str, Any]] | None,
    steps: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Keep only success entries that truly advance a checklist step.

    Per checklist index only the LAST successful cover is kept, and each kept
    entry carries an ``intent`` derived from the step description — so wrong
    intermediate journal values (test10, 汉东省院, …) never reach the LLM.
    """
    by_order: dict[int, dict[str, Any]] = {}
    for i, s in enumerate(steps or []):
        o = int(s.get("step_order") or s.get("step_number") or i + 1)
        by_order[o] = s

    last_cover: dict[int, dict[str, Any]] = {}
    dropped_noise = 0
    for e in journal or []:
        idx = parse_checklist_index(
            e.get("checklist_note"),
            explicit=e.get("checklist_index"),
        )
        if idx is None or not e.get("success"):
            dropped_noise += 1
            continue
        step_rec = by_order.get(idx)
        desc = str(
            (step_rec or {}).get("description")
            or (step_rec or {}).get("original_description")
            or e.get("checklist_note")
            or ""
        )
        if not journal_entry_covers_checklist(e, step_description=desc):
            dropped_noise += 1
            continue
        item = dict(e)
        item["intent"] = _step_intent_text(step_rec)
        last_cover[idx] = item  # last successful cover wins

    cleaned = [last_cover[k] for k in sorted(last_cover)]
    if dropped_noise:
        logger.info(
            "journal sanitized for synth: kept=%s dropped_noise=%s",
            len(cleaned),
            dropped_noise,
        )
    return cleaned


# UI field labels that appear in 【…】 but are not the value the script must type/click.
_FIELD_LABEL_SKIP = re.compile(
    r"^(?:单位选择|请选择单位|用户名|请输入用户名|密码|请输入密码|"
    r"关键词|筛选|搜索|输入框|下拉框|文本框|按钮)$"
)


def extract_required_targets(steps: list[dict[str, Any]] | None) -> list[str]:
    """Target strings a synthesized script must reference (click/fill intents).

    Prefer structured ``value`` (what to type/select). Fall back to bracket
    labels / target_name only when they look like real option/button text —
    not field labels like 用户名 / 单位选择. Close-message steps are excluded.
    """
    out: list[str] = []
    seen: set[str] = set()

    def _add(v: str) -> None:
        v = clean_target_name(v)
        if not v or len(v) < 2 or v in seen:
            return
        if re.fullmatch(r"(?:点击|输入|选择|打开|关闭|提交|确认|确定|取消)", v):
            return
        if _FIELD_LABEL_SKIP.match(v):
            return
        seen.add(v)
        out.append(v)

    for s in steps or []:
        desc = str(s.get("description") or s.get("original_description") or "")
        if is_close_messages_checklist_step(desc):
            continue
        st = s.get("structured_step") if isinstance(s.get("structured_step"), dict) else {}
        if is_press_key_checklist_step(desc) or str(st.get("action") or "").lower() == "press_key":
            # 按键步骤由键覆盖检查负责：键名会归一化（ESC→Escape），不要求原始写法出现
            continue
        # Prefer value (typed/selected content) as the must-appear string
        if st.get("value") is not None and str(st.get("value")).strip():
            val = str(st["value"]).strip()
            # Full URLs are navigation intents; scripts may wait_for_url / use origin
            if not re.match(r"https?://", val, re.I):
                _add(val)
            # Also keep button labels like 登录 when value is absent-ish
            continue
        # No value → use 【…】 labels and target_name (e.g. 登录 button)
        for m in re.finditer(r"【([^】]+)】", desc):
            _add(m.group(1))
        if st.get("target_name"):
            _add(str(st["target_name"]))
        # Bare text after 选择/输入 without brackets, e.g. "选择京州市院"
        # 036 修复：排除全角括号——「导出报表为 CSV 文件（点击导出会触发文件下载）」
        # 曾被误提取为 '导出会触发文件下载）'（含右括号的句子片段），
        # 导致合法合成脚本被覆盖检查判失败、白白回落 OTA
        m = re.search(r"(?:选择|输入|点击)\s*([^\s【】（），,。；;]+)\s*$", desc)
        if m:
            _add(m.group(1))
    return out


def extract_required_keys(steps: list[dict[str, Any]] | None) -> list[str]:
    """按键步骤要求的键序列（N 个按键步骤 → N 次 press，用于覆盖检查）。"""
    from core.replay_resolve import press_key_for_step

    keys: list[str] = []
    for s in steps or []:
        key = press_key_for_step(s)
        if key:
            keys.append(key)
    return keys


def _missing_required_keys(script: str, steps: list[dict[str, Any]] | None) -> list[str]:
    required = extract_required_keys(steps)
    if not required:
        return []
    missing: list[str] = []
    for key in dict.fromkeys(required):
        need = required.count(key)
        have = script.count(f'press("{key}")') + script.count(f"press('{key}')")
        if have < need:
            missing.append(f"key {key} x{need - have}")
    return missing


def check_script_covers_intents(
    script: str,
    steps: list[dict[str, Any]] | None,
) -> list[str]:
    """Return required target strings / key presses missing from the script."""
    body = script or ""
    missing = [t for t in extract_required_targets(steps) if t not in body]
    missing.extend(_missing_required_keys(body, steps))
    return missing


# 036+：诊断脚本步骤（run_script）无法忠实固化到 Playwright 脚本——
# 实测（case 700）：合成器把「用诊断脚本查询数据库…」写成 sqlite 探测函数，回放"通过"但
# 实际未验证任何东西（假通过）。含此类步骤的用例禁用编译先行/固化回放，始终走 OTA。
_RUN_SCRIPT_STEP_RE = re.compile(
    r"诊断脚本|执行脚本|写代码|run_script|查询数据库|数据库查询|查库", re.I,
)


def case_requires_run_script(steps: list[dict[str, Any]] | None) -> bool:
    """用例是否含诊断脚本意图的步骤（true → 不走编译先行/固化回放）。"""
    for s in steps or []:
        if not isinstance(s, dict):
            continue
        desc = str(s.get("description") or s.get("original_description") or "")
        if _RUN_SCRIPT_STEP_RE.search(desc):
            return True
    return False


# 037：验证码断点（captcha breakpoint）——含验证码步骤的用例不能整案固化
# （合成脚本无法真实识别验证码，会造假/必败）。策略：验证码步骤之后的部分（尾段）
# 可固化回放；验证码及之前的部分（头段）每次实时执行（solve_captcha 模型读图）。
_CAPTCHA_STEP_RE = re.compile(r"验证码|captcha|图形码|校验码|识别码", re.I)


def captcha_breakpoint_index(steps: list[dict[str, Any]] | None) -> int | None:
    """最后一个含验证码语义步骤的 step_order（无则 None）。"""
    last: int | None = None
    for s in steps or []:
        if not isinstance(s, dict):
            continue
        desc = str(s.get("description") or s.get("original_description") or "")
        order = int(s.get("step_order") or s.get("step_number") or 0)
        if order and _CAPTCHA_STEP_RE.search(desc):
            last = max(last or 0, order)
    return last


def case_requires_captcha(steps: list[dict[str, Any]] | None) -> bool:
    """用例是否含验证码语义步骤（true → 断点策略：头段实时 + 尾段回放）。"""
    return captcha_breakpoint_index(steps) is not None


def captcha_tail_steps(steps: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """验证码断点之后的步骤（尾段；无验证码步骤或尾段为空 → []）。"""
    idx = captcha_breakpoint_index(steps)
    if idx is None:
        return []
    out: list[dict[str, Any]] = []
    for s in steps or []:
        if not isinstance(s, dict):
            continue
        if int(s.get("step_order") or s.get("step_number") or 0) > idx:
            out.append(s)
    return out


# 选择器类 API：参数就是 Playwright selector，绝不能是快照 ref
_SELECTOR_CALL_RE = re.compile(
    r"""\.(?:locator|wait_for_selector|query_selector|frame_locator|
          get_by_role|get_by_text|get_by_label|get_by_placeholder|get_by_title|
          get_by_alt_text|get_by_test_id)\s*\(\s*(['"])(.*?)\1""",
    re.X,
)
# 无参调用选择器 API：Frame.wait_for_selector() missing 1 required positional argument
_EMPTY_SELECTOR_CALL_RE = re.compile(
    r"""\.(?:locator|wait_for_selector|query_selector)\s*\(\s*\)"""
)
# 提示词明令禁止的固定等待（慢 + 抖动），仅告警不拒绝
_FORBIDDEN_WAIT_RE = re.compile(r"""\.(?:wait_for_timeout)\s*\(|\.wait_for\s*\(""")
_PRESS_CALL_RE = re.compile(r"""\.press\(\s*(['"])([^'"]+)\1\s*\)""")
_NAMED_KEYS = {
    "escape", "enter", "tab", "space", "backspace", "delete", "insert",
    "home", "end", "pageup", "pagedown", "arrowup", "arrowdown",
    "arrowleft", "arrowright", "capslock", "shift", "control", "alt",
    "meta", "numlock", "scrolllock", "printscreen", "pause",
}


def is_valid_press_key(key: str) -> bool:
    """Playwright 合法键名（含 修饰键+字母 组合）；文本被当键按是无效脚本。"""
    parts = [p.strip() for p in (key or "").split("+")]
    if not parts or any(not p for p in parts):
        return False
    for p in parts:
        low = p.lower()
        if low in _NAMED_KEYS or re.fullmatch(r"f\d{1,2}", low):
            continue
        if len(p) == 1 and p.isalnum():
            continue
        return False
    return True



def check_script_sanity(script: str) -> list[str]:
    """Return hard problems that make the synthesized script unrunnable.

    这些是「必然失败」而非「风格问题」，命中即拒绝入库：坏脚本一旦被固化，
    下次执行会优先直跑它（compiled_script first），白白超时后才回退 nl_goal。

    覆盖的真实线上失败：
    - ``waiting for locator("e3")`` / ``locator("f3e24")``：快照 ref 被当成 CSS
    - ``Frame.wait_for_selector() missing 1 required positional argument``
    - ``frame`` 变量未定义（LLM 凭想象引入 iframe 对象）
    """
    body = script or ""
    problems: list[str] = []

    try:
        tree = ast.parse(body)
    except SyntaxError as exc:
        return [f"script is not valid Python: {exc}"]

    for m in _SELECTOR_CALL_RE.finditer(body):
        raw = m.group(2).strip()
        if is_ephemeral_locator_ref(raw):
            problems.append(f"ephemeral snapshot ref used as a locator: {raw!r}")

    if _EMPTY_SELECTOR_CALL_RE.search(body):
        problems.append("selector API called without a selector")

    for m in _PRESS_CALL_RE.finditer(body):
        key = m.group(2)
        if not is_valid_press_key(key):
            problems.append(f"invalid key press: {key!r}")

    # 037 实测：LLM 合成脚本可能漏 await（RuntimeWarning: coroutine was never awaited），
    # 断言实际不执行 → 回放"通过"是假的。凡未包在 await 里的 to_* 断言调用一律拒收。
    for node in ast.walk(tree):
        if not isinstance(node, ast.Expr):
            continue
        call = node.value
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        if isinstance(func, ast.Attribute) and func.attr.startswith("to_"):
            problems.append(
                f"un-awaited Playwright assertion: .{func.attr}() never awaited"
            )

    # 未定义的 frame / self.frame 变量
    assigned: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            assigned.add(node.id)
        elif isinstance(node, ast.arg):
            assigned.add(node.arg)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Load)
            and node.id == "frame"
            and "frame" not in assigned
        ):
            problems.append("undefined variable 'frame' referenced")
            break

    return problems


def check_script_warnings(script: str) -> list[str]:
    """Non-fatal smells worth logging (fixed sleeps defeat Playwright auto-wait)."""
    if _FORBIDDEN_WAIT_RE.search(script or ""):
        return ["script uses fixed waits (wait_for_timeout / locator.wait_for)"]
    return []


_UNICODE_LOOKALIKES: tuple[tuple[str, str], ...] = (
    ("→", "->"), ("⇒", "=>"), ("➜", "->"), ("⟶", "->"), ("←", "<-"),
    ("：", ":"), ("，", ","), ("。", "."), ("、", ","),
    ("（", "("), ("）", ")"), ("【", "["), ("】", "]"),
    ("「", '"'), ("」", '"'), ("『", '"'), ("』", '"'),
    ("“", '"'), ("”", '"'), ("‘", "'"), ("’", "'"),
    ("…", "..."), ("——", "--"), ("—", "-"), ("–", "-"), ("−", "-"),
    ("～", "~"),
    ("％", "%"), ("＋", "+"), ("－", "-"), ("＝", "="),
    ("！", "!"), ("？", "?"), ("；", ";"),
)


def repair_unicode_lookalikes(script: str) -> str:
    """Replace unicode punctuation/arrows with ASCII equivalents.

    Qwen 常在代码里混入全角标点与 → 箭头，导致 ast 解析失败。
    只改代码区：字符串字面值与注释原样保留（字面值可能是覆盖门要验的
    目标，注释本就不影响解析）。修完后调用方仍重跑覆盖+sanity 双门。
    """
    lines: list[str] = []
    for line in (script or "").splitlines():
        lines.append(_repair_code_span(line))
    repaired = _strip_trailing_arrow_annotations("\n".join(lines))
    return _strip_leading_prose(repaired)


def _repair_code_span(line: str) -> str:
    """Apply the lookalike map to the code part of one line only."""
    code_end = _code_span_end(line)
    head, tail = line[:code_end], line[code_end:]
    for src, dst in _UNICODE_LOOKALIKES:
        if src in head:
            head = head.replace(src, dst)
    return head + tail


def _code_spans(line: str) -> list[tuple[int, int]]:
    """Ranges of one line that are real code (not strings/comments)."""
    spans: list[tuple[int, int]] = []
    start = 0
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if line.startswith('"""', i) or line.startswith("'''", i):
            spans.append((start, i))
            q = line[i]
            i += 3
            while i < n and not line.startswith(q * 3, i):
                i += 2 if line[i] == "\\" else 1
            i += 3
            start = i
            continue
        if ch in ("'", '"'):
            spans.append((start, i))
            q = ch
            i += 1
            while i < n and line[i] != q:
                i += 2 if line[i] == "\\" else 1
            i += 1
            start = i
            continue
        if ch == "#":
            spans.append((start, i))
            return [(a, b) for a, b in spans if a < b]
        i += 1
    spans.append((start, n))
    return [(a, b) for a, b in spans if a < b]


def _repair_code_span(line: str) -> str:
    """Apply the lookalike map to code spans of one line only."""
    chars = list(line)
    for a, b in _code_spans(line):
        seg = "".join(chars[a:b])
        for src, dst in _UNICODE_LOOKALIKES:
            if src in seg:
                seg = seg.replace(src, dst)
        chars[a:b] = list(seg)
    return "".join(chars)


_CODE_START_PREFIXES = (
    "import ", "from ", "async ", "def ", "#", "@", '"""', "'''",
)


def _strip_leading_prose(body: str) -> str:
    """Drop LLM preamble lines before the first code/comment line.

    模型偶尔在代码块首行写标题（如 `— 登录脚本`），字符替换救不了
    非注释散文行，直接删到第一个代码行。
    """
    lines = (body or "").splitlines()
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if not s or s.startswith(_CODE_START_PREFIXES):
            break
        i += 1
    return "\n".join(lines[i:]) if i else body


def _strip_trailing_arrow_annotations(body: str) -> str:
    """Cut `-> comment` tails the model appends after real statements.

    `->` 只在 def 行合法；其他行的 `->`（字符串内除外）必是伪代码批注，
    截掉箭头及之后内容，保留前面真实语句。
    """
    out: list[str] = []
    for line in (body or "").splitlines():
        stripped = line.strip()
        if (
            not stripped
            or stripped.startswith(("#", "def ", "async def ", "class ", "@"))
            or "->" not in line
        ):
            out.append(line)
            continue
        cut = _arrow_outside_string(line)
        out.append(line[:cut].rstrip() if cut is not None else line)
    return "\n".join(out)


def _arrow_outside_string(line: str) -> int | None:
    """Return index of `->` outside string literals, else None."""
    quote: str | None = None
    triple = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if quote is None:
            if line.startswith('"""', i) or line.startswith("'''", i):
                quote = line[i]
                triple = True
                i += 3
                continue
            if ch in ("'", '"'):
                quote = ch
                triple = False
                i += 1
                continue
            if line.startswith("->", i):
                return i
        else:
            if ch == "\\":
                i += 2
                continue
            if triple and line.startswith(quote * 3, i):
                quote = None
                triple = False
                i += 3
                continue
            if not triple and ch == quote:
                quote = None
        i += 1
    return None


def _accept_synthesized_script(
    script: str,
    *,
    case_id: int | None = None,
    steps: list[dict[str, Any]] | None = None,
) -> str:
    """Reject unrunnable scripts so a broken locator never gets persisted."""
    problems = check_script_sanity(script)
    # 描述里的【】「」等括号不得进入 URL 字面值（曾实现在 goto 带上「】」→ 404）
    bad_url = re.search(r"https?://[^\s\"']*[【】「」]", script or "")
    if bad_url:
        problems = list(problems) + [
            "URL contains CJK bracket: " + bad_url.group(0)[:80]
        ]
    if problems and any("not valid Python" in p for p in problems):
        repaired = repair_unicode_lookalikes(script)
        if repaired != script:
            logger.info(
                "synth script repaired unicode lookalikes case=%s", case_id
            )
            problems = check_script_sanity(repaired)
            if not problems and steps is not None:
                missing = check_script_covers_intents(repaired, steps)
                if missing:
                    problems = [
                        "repair broke required literals: " + ", ".join(missing)
                    ]
            if not problems:
                script = repaired
    if problems:
        logger.warning(
            "synthesized script rejected case=%s problems=%s",
            case_id, problems,
        )
        raise ValueError(
            "synthesized script failed sanity check: " + "; ".join(problems)
        )
    for warning in check_script_warnings(script):
        logger.warning("synthesized script smell case=%s: %s", case_id, warning)
    return script


async def synthesize_playwright_script(
    *,
    client: AsyncOpenAI,
    model: str,
    case_id: int,
    case_name: str,
    goal_text: str,
    journal: list[dict[str, Any]],
    steps: list[dict[str, Any]] | None = None,
    base_url: str | None = None,
    temperature: float = 0.1,
    no_navigation: bool = False,
) -> str:
    """Generate Playwright Python from successful journal (template-first)."""
    checklist = _checklist_for_synth(steps)
    journal_clean = sanitize_journal_for_synth(journal, steps)

    templated = try_build_templated_script(
        case_id=int(case_id),
        steps=steps,
        base_url=base_url,
        journal=journal_clean,
    )
    if templated:
        missing_t = check_script_covers_intents(templated, steps)
        if not missing_t:
            script = harden_locators_with_first(
                _ensure_entrypoint(templated, int(case_id))
            )
            try:
                script = _accept_synthesized_script(script, case_id=case_id, steps=steps)
            except ValueError as exc:
                logger.warning(
                    "templated script failed gates case=%s — falling back to LLM: %s",
                    case_id,
                    exc,
                )
            else:
                logger.info(
                    "synthesized script from templates case=%s bytes=%s",
                    case_id,
                    len(script),
                )
                return script
        logger.info(
            "templated script incomplete targets=%s — falling back to LLM case=%s",
            missing_t,
            case_id,
        )

    payload = {
        "case_id": int(case_id),
        "case_name": case_name,
        "base_url": base_url or "",
        "goal": goal_text,
        "checklist": checklist,
        "journal_clean": journal_clean,
        "template_hint": (templated[:4000] if templated else None),
    }
    required_literals = extract_required_targets(steps)
    literal_rule = (
        f"HARD RULE: 以下字面值必须原样出现在代码中（缺一不可）："
        f"{required_literals}\n" if required_literals else ""
    )
    required_keys = extract_required_keys(steps)
    key_rule = (
        f"HARD RULE: 按键步骤必须逐个表达，每个用 await page.keyboard.press(\"<键名>\") "
        f"调用一次（共 {len(required_keys)} 次，顺序：{required_keys}）；"
        f"键名用 Playwright 规范名（Escape/Enter/Tab/F5…），不得省略、不得合并。\n"
        if required_keys else ""
    )
    user = (
        f"Synthesize async Playwright script for case_id={int(case_id)}.\n"
        f"Function name MUST be: async def test_case_{int(case_id)}(page)\n"
        f"The CHECKLIST is the source of truth — every action must fulfill it.\n"
        f"Prefer journal_clean[].replay strategies; NEVER emit snapshot refs.\n"
        f"Use ASCII punctuation only in code (no → ， ： （ ） 「 」).\n"
        f"等待/观察类步骤用 await expect(...)/wait_for_selector 表达，"
        f"禁止用 keyboard.press 输入文本。\n"
        f"下拉选择步骤：优先 select_option(label=\"<选项可见文本>\")（文本取自 journal 该步 value），"
        f"不确定内部 value 时禁止编造编码；定位用 page.get_by_role(\"combobox\") 或 journal 里的定位符。\n"
        f"断言必须针对可见元素或控件状态：原生 select 的 option 文本不可见，"
        f"下拉断言用 expect(<combobox>).to_have_value(...) 或 to_contain_text(...)，"
        f"禁止对 option 文本使用 to_be_visible。\n"
        f"{literal_rule}{key_rule}\n"
        f"CONTEXT JSON:\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n"
    )
    # 思考模式保持开启（调用方显式需要推理能力）；解析经共享提取器
    # 兼容思考字段（content 为空时回退 reasoning），只加鲁棒性不减能力。
    from core.precondition import extract_response_text
    resp = await client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": (
                SYNTH_SYSTEM
                + (
                    "\nIMPORTANT (segment script): the browser is ALREADY on the correct page "
                    "state — a previous real-time segment (including login/captcha) has just "
                    "completed in the SAME browser session. Do NOT include any page.goto / "
                    "navigation calls; start from the current page state.\n"
                    if no_navigation else ""
                )
            )},
            {"role": "user", "content": user},
        ],
        temperature=temperature,
        max_tokens=8192,
    )
    raw_message = resp.choices[0].message
    script = _strip_fences(extract_response_text(raw_message))
    if not script or "async def" not in script:
        logger.warning(
            "synth response unparseable content_len=%s reasoning_len=%s",
            len(getattr(raw_message, "content", None) or ""),
            len(getattr(raw_message, "reasoning_content", None) or ""),
        )
    if not script or "async def" not in script:
        raise ValueError("LLM returned empty/invalid Playwright script")
    script = harden_locators_with_first(_ensure_entrypoint(script, int(case_id)))
    try:
        _require_coverage(script, steps, case_id)
        return _accept_synthesized_script(script, case_id=case_id, steps=steps)
    except ValueError as exc:
        logger.warning(
            "synthesis gates failed case=%s — one repair attempt: %s", case_id, exc
        )
        repaired = await repair_playwright_script(
            client=client,
            model=model,
            case_id=int(case_id),
            script=script,
            error=str(exc),
            journal=journal_clean,
            steps=steps,
        )
        _require_coverage(repaired, steps, case_id)
        return _accept_synthesized_script(repaired, case_id=case_id, steps=steps)


def _require_coverage(
    script: str, steps: list[dict[str, Any]] | None, case_id: int
) -> None:
    missing = check_script_covers_intents(script, steps)
    if missing:
        logger.warning(
            "synthesized script missing required targets %s case=%s", missing, case_id
        )
        raise ValueError(
            "synthesized script missing required targets: " + ", ".join(missing)
        )


async def repair_playwright_script(
    *,
    client: AsyncOpenAI,
    model: str,
    case_id: int,
    script: str,
    error: str,
    journal: list[dict[str, Any]] | None = None,
    steps: list[dict[str, Any]] | None = None,
    temperature: float = 0.1,
) -> str:
    """One-shot repair after dry-run failure (checklist still the source of truth)."""
    checklist = _checklist_for_synth(steps)
    user = (
        f"case_id={int(case_id)}\n"
        f"DRY-RUN ERROR:\n{error}\n\n"
        f"CURRENT SCRIPT:\n{script}\n\n"
        f"CHECKLIST (source of truth):\n{json.dumps(checklist, ensure_ascii=False, indent=2)}\n\n"
        f"JOURNAL (optional):\n{json.dumps(journal or [], ensure_ascii=False)[:20000]}\n"
    )
    resp = await client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "system",
                "content": REPAIR_SYSTEM_PROMPT.replace("{case_id}", str(int(case_id))),
            },
            {"role": "user", "content": user},
        ],
        temperature=temperature,
        max_tokens=8192,
    )
    from core.precondition import extract_response_text as _rt
    fixed = _strip_fences(_rt(resp.choices[0].message))
    if not fixed or "async def" not in fixed:
        raise ValueError("LLM repair returned empty/invalid script")
    fixed = harden_locators_with_first(_ensure_entrypoint(fixed, int(case_id)))
    missing = check_script_covers_intents(fixed, steps)
    if missing:
        raise ValueError(
            "repaired script missing required targets: " + ", ".join(missing)
        )
    return _accept_synthesized_script(fixed, case_id=case_id, steps=steps)


# ── 编译先行：步骤 → 脚本（无 journal 场景）──────────────────────────────────

SYNTH_FROM_STEPS_SYSTEM = """You write a durable Playwright async Python script for a UI test case \
BEFORE it has ever been executed. There is NO action journal — the checklist steps are the only \
source of truth. This script is the FIRST-RUN attempt; if it fails, the platform falls back to a \
smart agent loop, so correctness and robustness matter more than cleverness.

Rules:
1. Function name: async def test_case_<case_id>(page) -> None
2. Fulfil EVERY checklist step. Every assertion step (断言/验证/检查) must become an \
   `expect(...)` assertion that would fail if the expectation did not hold.
3. Concrete values (usernames, passwords, option texts, expected texts) must appear VERBATIM. \
   Never invent or alter values.
4. Locators: prefer page.get_by_role(...) / page.get_by_label(...) / page.get_by_placeholder(...); \
   chain fallbacks with .or_(...) and finish with .first. NEVER emit snapshot refs (e1 / f1e2).
5. Navigation: page.goto(<url>, wait_until='domcontentloaded'); at most one navigation unless a \
   step explicitly opens another page.
6. Waits: rely on Playwright auto-wait and expect(...) timeouts only. NEVER use \
   page.wait_for_timeout / asyncio.sleep / networkidle.
7. ASCII punctuation only in code (no → ， ： （ ） 「 」).
8. Output ONLY the Python code, no prose.
"""


_PARAM_RE = re.compile(r"\{\{\s*[A-Za-z_][A-Za-z0-9_]*\s*\}\}")


def case_is_parameterized(steps: list[dict] | None) -> bool:
    """039：用例是否含参数占位符（参数化用例不做固化，避免用单组数据固化）。"""
    for step in steps or []:
        text = " ".join(
            str(part or "")
            for part in (
                step.get("description"),
                step.get("parsed_result"),
                step.get("expected_result"),
                step.get("structured_step"),
            )
        )
        if _PARAM_RE.search(text):
            return True
    return False



def _param_synth_steps(steps: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """039：把 {{name}} 换为合成期哨兵值（保证质量闸有字面值可查）。"""
    from core.dataset_variables import discover_parameters
    names = discover_parameters(steps)
    mapping = {n: f"__VTP_{n}__" for n in names}
    if not mapping:
        return [dict(s) for s in steps], []

    def _sub(value: Any) -> Any:
        if isinstance(value, str):
            import re as _re
            for name, token in mapping.items():
                value = _re.sub(r"\{\{\s*" + _re.escape(name) + r"\s*\}\}", token, value)
            # 模板只识别带引号的输入值：给合成期哨兵补引号（仅输入类步骤）
            value = _re.sub(
                r"(输入|填写|填入|键入)\s*(__VTP_[A-Za-z0-9_]+__)",
                r"\1「\2」",
                value,
            )
            return value
        if isinstance(value, dict):
            return {k: _sub(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_sub(v) for v in value]
        return value

    return [_sub(dict(step)) for step in steps], list(mapping.values())


def _restore_param_tokens(script: str | None, steps: list[dict[str, Any]], tokens: list[str]) -> str | None:
    if not script or not tokens:
        return script
    for token in tokens:
        if token.startswith("__VTP_") and token.endswith("__"):
            name = token[len("__VTP_"):-2]
            script = script.replace(token, "{{" + name + "}}")
    return script

async def synthesize_script_from_steps(
    *,
    client: AsyncOpenAI,
    model: str,
    case_id: int,
    case_name: str = "",
    steps: list[dict[str, Any]] | None,
    base_url: str | None = None,
    goal_text: str = "",
    temperature: float = 0.1,
    use_llm: bool = True,
    no_navigation: bool = False,
    parameterized: bool = False,
) -> str | None:
    """编译先行：从「用例步骤」直接生成可执行脚本（模板直译 → LLM 兜底 → 同一套质量闸）。

    与 ``synthesize_playwright_script``（跑成功后按 journal 合成）共用质量闸：
    语法/Unicode 修复、``.first`` 加固、字面值覆盖门。任何一环不达标返回 None，
    由调用方回落到 OTA 智能执行（绝不半吊子落库）。
    """
    steps = list(steps or [])
    if not steps:
        return None
    _param_tokens: list[str] = []
    if parameterized:
        steps, _param_tokens = _param_synth_steps(steps)

    from core.script_precompile import (
        build_script_from_steps,
        extract_step_literals,
        missing_step_literals,
    )

    _assert_steps = [
        s2 for s2 in steps
        if re.search(r"断言|验证|检查", str(s2.get("description") or ""))
    ]

    templated, unmapped = build_script_from_steps(
        case_id=int(case_id), case_name=case_name, steps=steps, base_url=base_url
    )
    # 037：尾段脚本（验证码断点）不得导航——模板含 goto，直接走 LLM 并附加禁导航规则
    if not no_navigation and templated and not unmapped:
        try:
            script = harden_locators_with_first(_ensure_entrypoint(templated, int(case_id)))
            script = _accept_synthesized_script(script, case_id=int(case_id), steps=steps)
            _missing_lit = missing_step_literals(script, steps)
            if _missing_lit:
                raise ValueError("缺少必需字面值: " + ", ".join(_missing_lit))
            if _assert_steps and "expect(" not in script:
                raise ValueError("缺少断言（用例有断言步骤，脚本无 expect）")
            if parameterized:
                script = _restore_param_tokens(script, steps, _param_tokens)
                from core.script_parameterize import parameterize_script
                script = parameterize_script(script, case_id=int(case_id))
            logger.info("precompile: 模板直译通过 case=%s bytes=%s", case_id, len(script))
            return script
        except ValueError as exc:
            logger.info("precompile: 模板未过闸 case=%s — %s（转 LLM）", case_id, exc)
    else:
        if no_navigation:
            logger.info("precompile: 尾段脚本（禁导航）跳过模板直译 case=%s（转 LLM）", case_id)
        else:
            logger.info(
                "precompile: 模板未完全覆盖 case=%s unmapped=%s（转 LLM）", case_id, unmapped
            )

    if not use_llm:
        return None

    checklist = _checklist_for_synth(steps)
    required_literals = extract_step_literals(steps)
    literal_rule = (
        "HARD RULE: these literals MUST appear verbatim in the code (never replace {{name}} placeholders): "
        + json.dumps(required_literals, ensure_ascii=False)
        + "\n"
        if required_literals
        else ""
    )
    _param_rule = ""
    if parameterized:
        from core.dataset_variables import discover_parameters
        _names = discover_parameters(steps)
        _param_rule = (
            "PARAMETERIZED CASE: the entry MUST be "
            f"async def test_case_{int(case_id)}(page, params=None); "
            "all values for placeholders MUST be read from the params dict, e.g. "
            "`params.get('username', '')` (never os.environ, never hardcoded). "
            f"Available params: {json.dumps(_names, ensure_ascii=False)}.\n"
        )
    user = (
        f"Write the first-run Playwright script for case_id={int(case_id)}.\n"
        f"Function name MUST be: async def test_case_{int(case_id)}(page)\n"
        f"{_param_rule}"
        f"base_url: {base_url or ''}\n"
        f"case_name: {case_name}\n"
        f"{literal_rule}\n"
        f"CHECKLIST (source of truth):\n"
        f"{json.dumps(checklist, ensure_ascii=False, indent=2)}\n"
    )
    try:
        from core.precondition import extract_response_text

        resp = await client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": (
                    SYNTH_FROM_STEPS_SYSTEM
                    + (
                        "\nIMPORTANT (segment script): the browser is ALREADY on the correct page "
                        "state — a previous real-time segment (including login/captcha) has just "
                        "completed in the SAME browser session. Do NOT include any page.goto / "
                        "navigation calls; start from the current page state.\n"
                        if no_navigation else ""
                    )
                )},
                {"role": "user", "content": user},
            ],
            temperature=temperature,
            max_tokens=8192,
        )
        raw_message = resp.choices[0].message
        script = _strip_fences(extract_response_text(raw_message))
        if not script or "async def" not in script:
            logger.warning(
                "precompile: LLM 输出无法解析 case=%s content_len=%s",
                case_id, len(getattr(raw_message, "content", None) or ""),
            )
            return None
        script = harden_locators_with_first(_ensure_entrypoint(script, int(case_id)))
        try:
            script = _accept_synthesized_script(script, case_id=int(case_id), steps=steps)
            _missing_lit = missing_step_literals(script, steps)
            if _missing_lit:
                raise ValueError("缺少必需字面值: " + ", ".join(_missing_lit))
        except ValueError as exc:
            logger.info("precompile: LLM 脚本未过闸 case=%s — %s（尝试修复一次）", case_id, exc)
            repaired = await repair_playwright_script(
                client=client,
                model=model,
                case_id=int(case_id),
                script=script,
                error=str(exc),
                journal=None,
                steps=steps,
            )
            repaired = harden_locators_with_first(_ensure_entrypoint(repaired, int(case_id)))
            script = _accept_synthesized_script(repaired, case_id=int(case_id), steps=steps)
            _missing_lit = missing_step_literals(script, steps)
            if _missing_lit:
                raise ValueError("缺少必需字面值: " + ", ".join(_missing_lit))
            if _assert_steps and "expect(" not in script:
                raise ValueError("缺少断言（用例有断言步骤，脚本无 expect）")
        if parameterized:
            script = _restore_param_tokens(script, steps, _param_tokens)
            from core.script_parameterize import parameterize_script
            script = parameterize_script(script, case_id=int(case_id))
        logger.info("precompile: LLM 生成通过 case=%s bytes=%s", case_id, len(script))
        return script
    except Exception:  # noqa: BLE001 — 编译失败一律回落 OTA，不阻断执行
        logger.warning("precompile: LLM 生成失败 case=%s（回落 OTA）", case_id, exc_info=True)
        return None
