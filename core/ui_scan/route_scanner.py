"""064：React / Vue 静态路由扫描。

纯 Python、无 Node 依赖。覆盖常见静态写法；解析不了的动态路由标记
``dynamic`` 并给出 warnings，由人工补录。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

SOURCE_EXTS = {".tsx", ".ts", ".jsx", ".js", ".vue"}
SKIP_DIRS = {"node_modules", "dist", "build", ".git", "coverage", ".next", ".nuxt"}

_JSX_ROUTE_RE = re.compile(r"<Route\b([^>]*?)/?>", re.S)
_ATTR_PATH_RE = re.compile(r"""\bpath\s*=\s*(?:\{\s*)?["'`]([^"'`]+)["'`]""")
_ATTR_COMP_RE = re.compile(r"""\b(?:component|element)\s*=\s*\{?\s*<([A-Z][\w.]*)""")
_ATTR_COMP_REF_RE = re.compile(r"""\bcomponent\s*=\s*\{?\s*([A-Z][\w.]*)""")

_OBJ_PATH_RE = re.compile(r"""\bpath\s*:\s*["'`]([^"'`]+)["'`]""")
_OBJ_NAME_RE = re.compile(r"""\bname\s*:\s*["'`]([^"'`]+)["'`]""")
_OBJ_COMPONENT_RE = re.compile(
    r"""\b(?:component|element)\s*:\s*(?:\(\)\s*=>\s*)?(?:lazy\s*\(\s*)?(?:\(\s*\)\s*=>\s*)?(?:import\s*\(\s*["'`]([^"'`]+)["'`]|([A-Z][\w.]*))"""
)
_OBJ_ELEMENT_RE = re.compile(r"""\belement\s*:\s*<([A-Z][\w.]*)""")

_IMPORT_DEFAULT_RE = re.compile(
    r"""import\s+([A-Z][\w]*)\s+from\s+["'`]([^"'`]+)["'`]"""
)
_IMPORT_LAZY_RE = re.compile(
    r"""(?:const|let|var)\s+([A-Z][\w]*)\s*=\s*(?:React\.)?lazy\s*\(\s*\(\)\s*=>\s*import\s*\(\s*["'`]([^"'`]+)["'`]"""
)
_VUE_IMPORT_RE = re.compile(
    r"""\b(?:component|element)\s*:\s*(?:\(\)\s*=>\s*)?import\s*\(\s*["'`]([^"'`]+)["'`]"""
)


@dataclass
class RouteEntry:
    route: str
    name: str = ""
    component_path: str | None = None
    status: str = "active"
    file: str | None = None

    def as_dict(self) -> dict:
        return {
            "route": self.route,
            "name": self.name,
            "component_path": self.component_path,
            "status": self.status,
            "file": self.file,
        }


@dataclass
class ScanResult:
    framework: str = "unknown"
    routes: list[RouteEntry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    scanned_files: int = 0

    def as_dict(self) -> dict:
        return {
            "framework": self.framework,
            "routes": [r.as_dict() for r in self.routes],
            "warnings": self.warnings,
            "scanned_files": self.scanned_files,
        }


def _iter_files(root: Path):
    count = 0
    for p in root.rglob("*"):
        if count >= 3000:
            break
        if not p.is_file() or p.suffix.lower() not in SOURCE_EXTS:
            continue
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        count += 1
        yield p


def _detect_framework(root: Path, files: list[Path]) -> str:
    pkg = root / "package.json"
    if pkg.exists():
        try:
            data = json.loads(pkg.read_text(encoding="utf-8", errors="ignore"))
            deps = {**((data.get("dependencies") or {})), **((data.get("devDependencies") or {}))}
            keys = set(deps)
            if any(k.startswith("vue-router") or k == "vue" for k in keys):
                return "vue"
            if any(k.startswith("react-router") for k in keys) or "react" in keys:
                return "react"
        except Exception:
            pass
    sample = "\n".join(
        p.read_text(encoding="utf-8", errors="ignore")[:20000] for p in files[:40]
    )
    if "vue-router" in sample or "createRouter(" in sample:
        return "vue"
    if "react-router" in sample or "<Route" in sample or "createBrowserRouter" in sample:
        return "react"
    return "unknown"


def _normalize_route(raw: str) -> str | None:
    value = (raw or "").strip()
    if not value or value.startswith(("http://", "https://", "#", "mailto:")):
        return None
    value = value.split("?")[0].split("#")[0]
    if not value.startswith("/"):
        return None
    value = re.sub(r"/{2,}", "/", value)
    if len(value) > 1:
        value = value.rstrip("/") or "/"
    return value


def _guess_name(route: str, component: str | None, explicit: str) -> str:
    if explicit.strip():
        return explicit.strip()
    if component:
        stem = Path(component.split("?")[0]).stem
        if stem and stem.lower() not in {"index", "app"}:
            return stem
    parts = [p for p in route.split("/") if p and not p.startswith(":")]
    return parts[-1] if parts else "首页"


def _object_span(text: str, pos: int) -> str:
    """返回包含 pos 的最近一层 ``{...}`` 文本（忽略字符串内的括号）。"""
    start = text.rfind("{", 0, pos)
    if start < 0:
        return text[max(0, pos - 120) : pos + 300]
    depth = 0
    quote = ""
    i = start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in ('"', "'", "`"):
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
        i += 1
    return text[start : start + 500]


def _resolve_imports(text: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for name, path in _IMPORT_DEFAULT_RE.findall(text):
        mapping[name] = path
    for name, path in _IMPORT_LAZY_RE.findall(text):
        mapping[name] = path
    return mapping


def _parse_file(path: Path, root: Path) -> tuple[list[RouteEntry], list[str]]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    rel = str(path.relative_to(root))
    imports = _resolve_imports(text)
    routes: list[RouteEntry] = []
    warnings: list[str] = []

    # 1) JSX <Route path="/x" element={<Page/>} />
    for m in _JSX_ROUTE_RE.finditer(text):
        attrs = m.group(1) or ""
        pm = _ATTR_PATH_RE.search(attrs)
        if not pm:
            continue
        route = _normalize_route(pm.group(1))
        if not route:
            continue
        comp = None
        cm = _ATTR_COMP_RE.search(attrs) or _ATTR_COMP_REF_RE.search(attrs)
        if cm:
            comp = imports.get(cm.group(1)) or cm.group(1)
        routes.append(RouteEntry(route=route, component_path=comp, file=rel))

    # 2) path: '/x', name, component/element
    for pm in _OBJ_PATH_RE.finditer(text):
        raw = pm.group(1)
        route = _normalize_route(raw)
        if not route:
            continue
        window = _object_span(text, pm.start())
        nm = _OBJ_NAME_RE.search(window)
        cm = (
            _OBJ_COMPONENT_RE.search(window)
            or _VUE_IMPORT_RE.search(window)
            or _OBJ_ELEMENT_RE.search(window)
        )
        comp = None
        if cm:
            groups = [g for g in cm.groups() if g]
            if groups:
                comp = groups[0]
                if comp in imports:
                    comp = imports[comp]
        routes.append(
            RouteEntry(
                route=route,
                name=nm.group(1) if nm else "",
                component_path=comp,
                file=rel,
            )
        )

    if not routes and ("<Route" in text or "routes" in text and "path" in text):
        warnings.append(f"{rel}: 发现路由相关代码但未解析出静态 path")
    return routes, warnings


def scan_repository(repo_dir: str | Path, source_root: str | None = None) -> ScanResult:
    repo = Path(repo_dir)
    if not repo.exists():
        return ScanResult(warnings=[f"仓库目录不存在: {repo}"])
    root = repo / source_root if source_root else repo
    if not root.exists():
        return ScanResult(warnings=[f"源码目录不存在: {root}"])

    files = list(_iter_files(root))
    result = ScanResult(framework=_detect_framework(root, files), scanned_files=len(files))

    by_route: dict[str, RouteEntry] = {}
    dynamic = 0
    for path in files:
        try:
            entries, warns = _parse_file(path, root)
        except Exception as exc:  # noqa: BLE001
            result.warnings.append(f"{path.name}: 解析失败 {exc}")
            continue
        result.warnings.extend(warns[:2])
        for e in entries:
            display = _guess_name(e.route, e.component_path, e.name)
            e.name = display
            if ":" in e.route or "*" in e.route:
                e.status = "dynamic"
                dynamic += 1
            if not e.name:
                result.warnings.append(f"{e.route}: 未识别页面名")
            old = by_route.get(e.route)
            # 同一路由多文件命中时优先保留有组件路径的
            if old is None or (not old.component_path and e.component_path):
                by_route[e.route] = e

    result.routes = sorted(by_route.values(), key=lambda r: (r.route != "/", r.route))
    if not result.routes:
        result.warnings.append(
            "未解析到路由；请确认仓库含 React Router / Vue Router 静态路由，或手工补录"
        )
    if dynamic:
        result.warnings.append(f"{dynamic} 条动态路由已标记 dynamic，MVP 不自动采集")
    return result
