# core/debug_session.py
"""080 用例调试器：本地 Playwright 逐步执行、断点/单步/重试/继续/停止。"""
from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from core.locator_chain import chain_to_python

STATES = ("READY", "RUNNING", "PAUSED", "STEPPING", "FINISHED", "FAILED", "STOPPED")


class DebugStopped(Exception):
    pass


class RetryStep(Exception):
    pass


@dataclass
class DebugSession:
    id: str
    case_id: int
    case_name: str
    project_id: int
    user_id: int
    steps: list[dict[str, Any]]
    base_url: str = ""
    browser: str = "chromium"
    headless: bool = True
    cookies: list[dict[str, Any]] = field(default_factory=list)
    token: str = ""
    state: str = "READY"
    current_order: Optional[int] = None
    breakpoints: set[int] = field(default_factory=set)
    step_mode: bool = False
    stop_requested: bool = False
    paused: bool = False
    until_order: Optional[int] = None
    last_error: Optional[str] = None
    commands: asyncio.Queue = field(default_factory=asyncio.Queue)
    events: asyncio.Queue = field(default_factory=asyncio.Queue)
    task: Optional[asyncio.Task] = None

    def emit(self, event: dict[str, Any]) -> None:
        try:
            self.events.put_nowait(event)
        except asyncio.QueueFull:
            pass

    def _set_state(self, state: str) -> None:
        self.state = state
        self.emit({"type": "state", "state": state, "current_order": self.current_order,
                   "done": [s["order"] for s in self.steps if s.get("done")],
                   "error": self.last_error})

    async def submit(self, cmd: str, **kwargs: Any) -> None:
        await self.commands.put({"cmd": cmd, **kwargs})

    async def _handle_command(self, item: dict[str, Any]) -> None:
        cmd = item.get("cmd")
        if cmd == "pause":
            self.paused = True
        elif cmd == "resume" or cmd == "continue":
            self.paused = False
            self.step_mode = False
        elif cmd == "next":
            self.paused = False
            self.step_mode = True
        elif cmd == "until":
            self.until_order = int(item.get("step_order") or 0) or None
            self.paused = False
            self.step_mode = False
        elif cmd == "retry":
            raise RetryStep()
        elif cmd == "stop":
            self.stop_requested = True
            self.paused = False
        elif cmd == "breakpoint":
            order = int(item.get("step_order") or 0)
            if item.get("enabled", True):
                self.breakpoints.add(order)
            else:
                self.breakpoints.discard(order)

    async def _checkpoint(self) -> None:
        # 先消费已排队的命令
        while True:
            try:
                item = self.commands.get_nowait()
            except asyncio.QueueEmpty:
                break
            await self._handle_command(item)
        if self.stop_requested:
            raise DebugStopped()
        if self.paused or self.current_order in self.breakpoints or self.step_mode or \
                (self.until_order is not None and self.current_order == self.until_order):
            self.paused = True
            self.until_order = None
            self._set_state("PAUSED")
            while self.paused:
                item = await self.commands.get()
                try:
                    await self._handle_command(item)
                except RetryStep:
                    return
                except DebugStopped:
                    raise
                if self.stop_requested:
                    raise DebugStopped()

    async def _wait_if_paused(self) -> None:
        await self._checkpoint()

    async def run(self) -> None:
        from playwright.async_api import async_playwright

        self.state = "RUNNING"
        self._set_state("RUNNING")
        try:
            async with async_playwright() as pw:
                browser = await getattr(pw, self.browser).launch(headless=self.headless)
                ctx = await browser.new_context()
                if self.cookies:
                    try:
                        await ctx.add_cookies(self.cookies)
                    except Exception:
                        pass
                page = await ctx.new_page()
                if self.base_url:
                    try:
                        await page.goto(self.base_url, wait_until="domcontentloaded", timeout=30000)
                    except Exception as exc:
                        self.emit({"type": "log", "level": "warning", "message": f"打开环境失败: {exc}"})
                for step in self.steps:
                    if self.stop_requested:
                        raise DebugStopped()
                    self.current_order = int(step["order"])
                    # 单步/断点等待（在步骤开始前）
                    self.paused = bool(
                        self.step_mode or self.current_order in self.breakpoints or
                        (self.until_order is not None and self.current_order == self.until_order)
                    )
                    if self.paused:
                        self._set_state("PAUSED")
                    while True:
                        await self._checkpoint()
                        try:
                            await self._execute_step(page, step)
                            break
                        except RetryStep:
                            self.emit({"type": "log", "level": "info", "message": "重试当前步骤"})
                            continue
                    step["done"] = True
                    self.emit({"type": "step_result", "order": self.current_order,
                               "success": True, "current_order": self.current_order})
                self.state = "FINISHED"
                self._set_state("FINISHED")
                self.emit({"type": "done", "status": "FINISHED"})
        except DebugStopped:
            self.state = "STOPPED"
            self._set_state("STOPPED")
            self.emit({"type": "done", "status": "STOPPED"})
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            self.state = "FAILED"
            self._set_state("FAILED")
            self.emit({"type": "log", "level": "error", "message": str(exc)})
            self.emit({"type": "done", "status": "FAILED", "error": str(exc)})
        finally:
            try:
                await browser.close()  # type: ignore[name-defined]
            except Exception:
                pass

    async def _build_locator(self, page, step: dict[str, Any]):
        st = step.get("structured_step") or {}
        chain = st.get("locator_chain")
        if isinstance(chain, list) and chain:
            exprs = chain_to_python(chain)
            if exprs:
                for expr in exprs[:8]:
                    try:
                        loc = eval(expr, {"page": page})  # noqa: S307
                        if await loc.count() == 1:
                            return loc
                    except Exception:
                        continue
                return eval(exprs[0], {"page": page})  # noqa: S307
        loc = st.get("playwright_locator")
        if loc:
            s = str(loc).strip()
            if s.startswith("page."):
                s = s[5:]
            return eval(f"page.{s}", {"page": page})  # noqa: S307
        selector = st.get("selector") or ""
        if selector:
            return page.locator(selector)
        return None

    async def _execute_step(self, page, step: dict[str, Any]) -> None:
        st = step.get("structured_step") or {}
        action = str(st.get("action") or "").lower()
        value = st.get("value")
        name = st.get("target_name") or step.get("description") or ""
        self.emit({"type": "log", "level": "info",
                   "message": f"步骤 {self.current_order}: {step.get('description') or action}",
                   "step_order": self.current_order})
        if action in ("goto", "navigate", "browser_navigate"):
            url = str(value or st.get("target_name") or "")
            if not url.startswith("http"):
                url = (self.base_url.rstrip("/") + "/" + url.lstrip("/")) if self.base_url else url
            if not url.startswith("http"):
                raise RuntimeError(f"goto 缺少 URL: {url}")
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            return
        if action in ("press_key", "browser_press_key", "press"):
            await page.keyboard.press(str(value or "Enter"))
            return
        if action in ("wait", "wait_for_timeout"):
            await page.wait_for_timeout(int(value or 500))
            return
        loc = await self._build_locator(page, step)
        if action in ("click", "double_click", "right_click"):
            if loc is None:
                if name:
                    loc = page.get_by_text(str(name), exact=False)
                else:
                    raise RuntimeError("click 步骤缺少定位器和描述")
            if action == "double_click":
                await loc.first.dblclick(timeout=15000)
            elif action == "right_click":
                await loc.first.click(button="right", timeout=15000)
            else:
                await loc.first.click(timeout=15000)
            return
        if action in ("fill", "input", "type"):
            if loc is None:
                if st.get("target_name"):
                    loc = page.get_by_placeholder(str(st.get("target_name")))
                else:
                    raise RuntimeError("fill 步骤缺少定位器")
            await loc.first.fill(str(value or ""), timeout=15000)
            return
        if action in ("select", "browser_select_option"):
            if loc is None:
                raise RuntimeError("select 步骤缺少定位器")
            await loc.first.select_option(str(value or ""), timeout=15000)
            return
        if action in ("hover",):
            if loc is None:
                raise RuntimeError("hover 步骤缺少定位器")
            await loc.first.hover(timeout=15000)
            return
        if action == "assert_text":
            from playwright.async_api import expect
            if loc is None:
                if not name:
                    raise RuntimeError("assert_text 缺少定位器/文本")
                loc = page.get_by_text(str(name), exact=False)
            if value:
                await expect(loc.first).to_contain_text(str(value), timeout=10000)
            return
        if action == "assert_visible":
            from playwright.async_api import expect
            if loc is None:
                if not name:
                    raise RuntimeError("assert_visible 缺少定位器")
                loc = page.get_by_text(str(name), exact=False)
            await expect(loc.first).to_be_visible(timeout=10000)
            return
        raise RuntimeError(f"调试器暂不支持动作: {action or 'unknown'}（{name}）")


_SESSIONS: dict[str, DebugSession] = {}


def new_session(**kwargs: Any) -> DebugSession:
    sid = uuid.uuid4().hex[:12]
    token = uuid.uuid4().hex
    sess = DebugSession(id=sid, token=token, **kwargs)
    _SESSIONS[sid] = sess
    return sess


def get_session(session_id: str) -> Optional[DebugSession]:
    return _SESSIONS.get(session_id)


def drop_session(session_id: str) -> None:
    _SESSIONS.pop(session_id, None)
