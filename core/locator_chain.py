# core/locator_chain.py
"""080 元素库定位链：语义 locator 解析、候选链规范化与 Playwright Python 表达式生成。"""
from __future__ import annotations

import re
from typing import Any, Iterable

MAX_CHAIN = 8
LOCATOR_TYPES = {"role", "text", "testid", "placeholder", "label", "css", "xpath"}

_ROLE_RE = re.compile(
    r"""get_by_role\(\s*['"](?P<role>[^'"]+)['"]\s*(?:,\s*name\s*=\s*(?P<q>['"])(?P<name>.*?)(?P=q))?\s*\)""",
    re.S,
)
_STR_RE = re.compile(
    r"""get_by_(?P<kind>text|test_id|placeholder|label)\(\s*(?P<q>['"])(?P<val>.*?)(?P=q)\s*(?:,\s*exact\s*=\s*(?P<exact>True|true|False|false))?\s*\)""",
    re.S,
)
_LOC_RE = re.compile(r"""(?:locator\(|(?:css|xpath)=)\s*(?P<q>['"])(?P<val>.*?)(?P=q)\s*\)?""", re.S)
_ROLE_SPEC_RE = re.compile(r"^(?P<role>[a-zA-Z]+)::(?P<name>.+)$")


def _clean_str(v: Any) -> str:
    return str(v if v is not None else "").strip()


def normalize_candidate(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    t = _clean_str(raw.get("type") or raw.get("locator_type")).lower()
    if t in ("test_id", "test-id"):
        t = "testid"
    if t == "role":
        role = _clean_str(raw.get("role"))
        name = _clean_str(raw.get("name") or raw.get("value"))
        if not role and "::" in name:
            m = _ROLE_SPEC_RE.match(name)
            if m:
                role, name = m.group("role"), m.group("name").strip()
        if not role:
            return None
        c: dict[str, Any] = {"type": "role", "role": role}
        if name:
            c["name"] = name
        if raw.get("exact") is not None:
            c["exact"] = bool(raw.get("exact"))
        for k in ("source", "healed_at"):
            if raw.get(k):
                c[k] = raw[k]
        return c
    val = _clean_str(raw.get("value") or raw.get("locator_value"))
    if t in ("text", "testid", "placeholder", "label"):
        if not val:
            return None
        c = {"type": t, "value": val}
        if raw.get("exact") is not None:
            c["exact"] = bool(raw.get("exact"))
        return c
    if t in ("css", "xpath"):
        if not val:
            return None
        return {"type": t, "value": val}
    if raw.get("role"):
        return normalize_candidate({**raw, "type": "role"})
    if val:
        return {"type": "css", "value": val}
    return None


def parse_locator(expr: str | None, *, locator_type: str | None = None,
                  strict: bool = False) -> dict[str, Any] | None:
    s = _clean_str(expr)
    if not s:
        return None
    if s.startswith("page."):
        s = s[5:]
    m = _ROLE_RE.search(s)
    if m:
        c = {"type": "role", "role": m.group("role")}
        if m.group("name"):
            c["name"] = m.group("name")
        return c
    m = _STR_RE.search(s)
    if m:
        t = {"test_id": "testid"}.get(m.group("kind"), m.group("kind"))
        c = {"type": t, "value": m.group("val")}
        if m.group("exact") is not None:
            c["exact"] = m.group("exact").lower() == "true"
        return c
    m = _LOC_RE.search(s)
    if m:
        t = "xpath" if s.startswith("xpath=") or "xpath=" in s else "css"
        return {"type": t, "value": m.group("val")}
    if locator_type in ("css", "xpath") and s:
        return {"type": locator_type, "value": s}
    if strict:
        return None
    return {"type": "css", "value": s}


def candidate_to_python(c: dict[str, Any], page: str = "page") -> str | None:
    c = normalize_candidate(c)
    if not c:
        return None
    p = page
    t = c["type"]
    if t == "role":
        if c.get("name"):
            return f"{p}.get_by_role({c['role']!r}, name={c['name']!r})"
        return f"{p}.get_by_role({c['role']!r})"
    if t == "text":
        if c.get("exact"):
            return f"{p}.get_by_text({c['value']!r}, exact=True)"
        return f"{p}.get_by_text({c['value']!r})"
    if t == "testid":
        return f"{p}.get_by_test_id({c['value']!r})"
    if t == "placeholder":
        return f"{p}.get_by_placeholder({c['value']!r})"
    if t == "label":
        return f"{p}.get_by_label({c['value']!r})"
    if t == "xpath":
        return f"{p}.locator({('xpath=' + c['value'])!r})"
    return f"{p}.locator({c['value']!r})"


def normalize_chain(chain: Iterable[Any] | None, *, primary: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in list(chain or []):
        c = normalize_candidate(raw if isinstance(raw, dict) else parse_locator(str(raw)))
        if not c:
            continue
        key = candidate_to_python(c) or ""
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(c)
        if len(out) >= MAX_CHAIN:
            break
    if primary:
        pc = normalize_candidate(primary)
        if pc:
            key = candidate_to_python(pc) or ""
            if key and key not in seen:
                out.insert(0, pc)
            elif key in seen:
                out = [pc] + [x for x in out if candidate_to_python(x) != key]
    return out[:MAX_CHAIN]


def chain_to_python(chain: Iterable[Any] | None, page: str = "page") -> list[str]:
    out: list[str] = []
    for c in chain or []:
        expr = candidate_to_python(c, page=page) if isinstance(c, dict) else None
        if expr:
            out.append(expr)
    return out
