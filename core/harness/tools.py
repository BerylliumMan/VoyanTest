from __future__ import annotations

import ast
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from core.harness.context import RunContext
from core.harness.graph import HarnessNode
from core.harness.trace import TraceRecorder
from core.locator_chain import chain_to_python

logger = logging.getLogger(__name__)

_ALLOWED_LOCATOR_ATTRS = {
    "get_by_role",
    "get_by_text",
    "get_by_test_id",
    "get_by_placeholder",
    "get_by_label",
    "get_by_alt_text",
    "get_by_title",
    "locator",
    "first",
    "last",
    "nth",
    "filter",
}


def _safe_locator(page, expr: str):
    """安全解析 Playwright 定位表达式（禁止 eval 任意代码）。

    仅允许 ``page.<allowed_method>(常量参数)...`` 形式，禁止属性下划线、
    变量、下标、lambda、推导式与任意函数调用。
    """
    text = str(expr or "").strip()
    for prefix in ("page.", "self.page."):
        if text.startswith(prefix):
            text = text[len(prefix):]
            break
    if not text:
        raise ValueError("定位表达式为空")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"定位表达式语法错误: {exc}") from exc

    def _const(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, (ast.List, ast.Tuple)):
            return [_const(x) for x in node.elts]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            value = _const(node.operand)
            if isinstance(value, (int, float)):
                return -value
        raise ValueError("定位表达式只允许常量参数")

    def _eval(node):
        if isinstance(node, ast.Name):
            if node.id == "page":
                return page
            raise ValueError("定位表达式不允许变量")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr not in _ALLOWED_LOCATOR_ATTRS:
                raise ValueError(f"不允许的定位属性: {node.attr}")
            return getattr(_eval(node.value), node.attr)
        if isinstance(node, ast.Call):
            func = node.func
            if not isinstance(func, ast.Attribute) or func.attr.startswith("_"):
                raise ValueError("定位表达式只允许调用定位方法")
            if func.attr not in _ALLOWED_LOCATOR_ATTRS:
                raise ValueError(f"不允许的定位方法: {func.attr}")
            args = [_const(a) for a in node.args]
            kwargs = {kw.arg: _const(kw.value) for kw in node.keywords if kw.arg}
            return getattr(_eval(func.value), func.attr)(*args, **kwargs)
        raise ValueError("定位表达式包含不允许的语法")

    return _eval(tree.body)


class LocatorResolutionError(RuntimeError):
    def __init__(self, message: str, *, candidates: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.candidates = candidates or []


@dataclass
class ToolSpec:
    name: str
    description: str = ""
    category: str = "browser"
    mutates: bool = False


@dataclass
class ToolResult:
    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "data": self.data, "error": self.error, "evidence": self.evidence}


TOOL_SPECS: dict[str, ToolSpec] = {
    "goto": ToolSpec("goto", "打开 URL", mutates=False),
    "click": ToolSpec("click", "点击唯一可见元素", mutates=True),
    "double_click": ToolSpec("double_click", "双击唯一可见元素", mutates=True),
    "right_click": ToolSpec("right_click", "右键点击唯一可见元素", mutates=True),
    "fill": ToolSpec("fill", "向输入框填写文本", mutates=True),
    "press_key": ToolSpec("press_key", "键盘按键", mutates=True),
    "select": ToolSpec("select", "下拉选择", mutates=True),
    "hover": ToolSpec("hover", "悬浮元素", mutates=True),
    "wait": ToolSpec("wait", "等待毫秒", mutates=False),
    "assert_text": ToolSpec("assert_text", "断言元素包含文本", mutates=False),
    "assert_visible": ToolSpec("assert_visible", "断言元素可见", mutates=False),
    "screenshot": ToolSpec("screenshot", "页面截图", mutates=False),
}


class ToolInvoker:
    """Harness 工具层：把 StepGraph 节点翻译成 Playwright 操作。

    v1 工具集合围绕浏览器；后续可注册 api/db/mock/plugin 工具。
    """

    def __init__(self, page, context: RunContext, trace: TraceRecorder):
        self.page = page
        self.context = context
        self.trace = trace
        self.artifacts_dir = Path(context.artifacts_dir or f"data/harness/{context.run_id}")
        self.screenshots_dir = self.artifacts_dir / "screenshots"

    def specs(self) -> list[dict[str, Any]]:
        return [{"name": s.name, "description": s.description,
                 "category": s.category, "mutates": s.mutates} for s in TOOL_SPECS.values()]

    async def invoke(self, action: str, node: HarnessNode) -> ToolResult:
        if action not in TOOL_SPECS:
            return ToolResult(False, error=f"不支持的工具: {action}（步骤 {node.order}）")
        handler = getattr(self, f"_tool_{action}", None)
        if handler is None:
            return ToolResult(False, error=f"工具未实现: {action}")
        started = time.monotonic()
        try:
            result = await handler(node)
            result.data.setdefault("action", action)
            result.data.setdefault("duration", round(time.monotonic() - started, 3))
            return result
        except LocatorResolutionError as exc:
            return ToolResult(False, error=str(exc), data={"candidates": exc.candidates})
        except Exception as exc:  # noqa: BLE001
            logger.warning("harness 工具执行失败 step=%s action=%s: %s", node.order, action, exc)
            return ToolResult(False, error=str(exc))

    # ---------- locator ----------

    async def _count_visible(self, loc) -> int:
        try:
            return await loc.count()
        except Exception:
            return 0

    async def _locate(self, node: HarnessNode):
        p = node.params or {}
        chain = p.get("locator_chain")
        candidates_info: list[dict[str, Any]] = []
        if isinstance(chain, list) and chain:
            for expr in chain_to_python(chain)[:8]:
                try:
                    loc = _safe_locator(self.page, expr)
                except Exception as exc:  # noqa: BLE001
                    candidates_info.append({"expr": expr, "count": 0, "error": str(exc)})
                    continue
                count = await self._count_visible(loc)
                visible = 0
                if count == 1:
                    try:
                        visible = 1 if await loc.first.is_visible() else 0
                    except Exception:
                        visible = 0
                candidates_info.append({"expr": expr, "count": count, "visible": visible})
                if count == 1 and visible:
                    return loc, "locator_chain", candidates_info
            if candidates_info:
                raise LocatorResolutionError(
                    f"元素链没有唯一可见元素（候选 {len(candidates_info)} 个）",
                    candidates=candidates_info,
                )
        pw = p.get("playwright_locator")
        if pw:
            try:
                loc = _safe_locator(self.page, str(pw))
                return loc, "playwright_locator", []
            except Exception as exc:  # noqa: BLE001
                raise LocatorResolutionError(f"playwright_locator 解析失败: {exc}") from exc
        selector = str(p.get("selector") or "").strip()
        if selector:
            loc = self.page.locator(selector)
            count = await self._count_visible(loc)
            if count == 1:
                return loc, "selector", [{"expr": selector, "count": count}]
            if count == 0:
                raise LocatorResolutionError(
                    f"页面上没有匹配元素: {selector}",
                    candidates=[{"expr": selector, "count": 0}],
                )
            raise LocatorResolutionError(
                f"选择器匹配 {count} 个元素，要求唯一: {selector}",
                candidates=[{"expr": selector, "count": count}],
            )
        name = str(p.get("target_name") or node.description or "").strip()
        if name:
            loc = self.page.get_by_text(name, exact=False)
            count = await self._count_visible(loc)
            if count >= 1:
                return loc, "text", [{"expr": f"text={name}", "count": count}]
        raise LocatorResolutionError("步骤缺少定位信息（元素链/playwright_locator/selector/目标名）")

    # ---------- tools ----------

    async def _tool_goto(self, node: HarnessNode) -> ToolResult:
        p = node.params or {}
        url = str(p.get("url") or p.get("value") or p.get("target_name") or "")
        if url and not url.startswith("http"):
            base = (self.context.base_url or "").rstrip("/")
            url = f"{base}/{url.lstrip('/')}" if base else url
        if not url.startswith("http"):
            return ToolResult(False, error=f"goto 缺少可访问 URL: {url}")
        await self.page.goto(url, wait_until="domcontentloaded", timeout=30000)
        return ToolResult(True, data={"url": url})

    def _locator_for(self, node: HarnessNode):
        # 供 click/fill 等复用：先定位并确保唯一
        return self._locate(node)

    async def _tool_click(self, node: HarnessNode) -> ToolResult:
        loc, source, candidates = await self._locate(node)
        await loc.first.click(timeout=15000)
        return ToolResult(True, data={"source": source, "candidates": candidates})

    async def _tool_double_click(self, node: HarnessNode) -> ToolResult:
        loc, source, _ = await self._locate(node)
        await loc.first.dblclick(timeout=15000)
        return ToolResult(True, data={"source": source})

    async def _tool_right_click(self, node: HarnessNode) -> ToolResult:
        loc, source, _ = await self._locate(node)
        await loc.first.click(button="right", timeout=15000)
        return ToolResult(True, data={"source": source})

    async def _tool_fill(self, node: HarnessNode) -> ToolResult:
        loc, source, _ = await self._locate(node)
        await loc.first.fill(str((node.params or {}).get("value") or ""), timeout=15000)
        return ToolResult(True, data={"source": source})

    async def _tool_press_key(self, node: HarnessNode) -> ToolResult:
        key = str((node.params or {}).get("value") or "Enter")
        await self.page.keyboard.press(key)
        return ToolResult(True, data={"key": key})

    async def _tool_select(self, node: HarnessNode) -> ToolResult:
        loc, source, _ = await self._locate(node)
        await loc.first.select_option(str((node.params or {}).get("value") or ""), timeout=15000)
        return ToolResult(True, data={"source": source})

    async def _tool_hover(self, node: HarnessNode) -> ToolResult:
        loc, source, _ = await self._locate(node)
        await loc.first.hover(timeout=15000)
        return ToolResult(True, data={"source": source})

    async def _tool_wait(self, node: HarnessNode) -> ToolResult:
        ms = int((node.params or {}).get("value") or node.params.get("ms") or 500)
        await self.page.wait_for_timeout(ms)
        return ToolResult(True, data={"ms": ms})

    async def _tool_assert_text(self, node: HarnessNode) -> ToolResult:
        from playwright.async_api import expect
        p = node.params or {}
        loc, source, _ = await self._locate(node)
        expected = str(p.get("value") or p.get("expected") or "")
        if not expected:
            return ToolResult(False, error="assert_text 缺少期望文本")
        await expect(loc.first).to_contain_text(expected, timeout=10000)
        return ToolResult(True, data={"source": source, "expected": expected})

    async def _tool_assert_visible(self, node: HarnessNode) -> ToolResult:
        from playwright.async_api import expect
        loc, source, _ = await self._locate(node)
        await expect(loc.first).to_be_visible(timeout=10000)
        return ToolResult(True, data={"source": source})

    async def _tool_screenshot(self, node: HarnessNode) -> ToolResult:
        path = await self.screenshot(node)
        return ToolResult(True, data={"path": path}, evidence=[path])

    async def screenshot(self, node: HarnessNode | None = None) -> str:
        self.screenshots_dir.mkdir(parents=True, exist_ok=True)
        name = f"step_{node.order if node else 'final'}.png"
        path = self.screenshots_dir / name
        try:
            await self.page.screenshot(path=str(path), full_page=False)
        except Exception as exc:  # noqa: BLE001
            logger.debug("harness 截图失败: %s", exc)
            return ""
        try:
            return str(path.relative_to(Path.cwd()))
        except ValueError:
            return str(path)
