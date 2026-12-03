"""077：客户端界面内嵌实时接管窗口。

复用 Playwright MCP 的截图与页面操作能力，在客户端本机展示当前浏览器画面，
支持点击、输入文本、按键，以及暂停/停止当前批次。
"""
from __future__ import annotations

import asyncio
import base64
import io
import logging
import queue

try:
    import customtkinter as ctk
    from PIL import Image
    HAS_CTK = True
except Exception:  # pragma: no cover
    ctk = None  # type: ignore
    Image = None  # type: ignore
    HAS_CTK = False

logger = logging.getLogger(__name__)


def _safe_result(fut) -> bool:
    try:
        return bool(fut.result())
    except Exception:  # noqa: BLE001
        return False


class TakeoverWindow:
    """实时接管窗口（Toplevel）。由 app._show_takeover_window() 在主线程创建。"""

    POLL_MS = 1200
    MAX_W = 960

    def __init__(self, app) -> None:
        if not HAS_CTK:
            raise RuntimeError("customtkinter 未安装")
        self.app = app
        self._closed = False
        self._img_w = 0
        self._img_h = 0
        self._disp_w = 0
        self._disp_h = 0
        self._ctk_image = None
        self._poll_job = None
        # 后台线程（asyncio loop）与 Tk 主线程之间只通过队列通信，禁止跨线程调 Tk
        self._ui_queue: "queue.Queue[tuple]" = queue.Queue()

        self.win = ctk.CTkToplevel(app._root)
        self.win.title("VoyanTest Agent — 实时接管")
        self.win.geometry("1040x820")
        self.win.protocol("WM_DELETE_WINDOW", self.close)

        top = ctk.CTkFrame(self.win, fg_color="transparent")
        top.pack(fill="x", padx=10, pady=(10, 4))
        self.status = ctk.CTkLabel(top, text="正在获取画面…", anchor="w")
        self.status.pack(side="left")
        ctk.CTkButton(top, text="暂停批次", width=90, command=self.on_pause).pack(side="right", padx=4)
        ctk.CTkButton(top, text="停止批次", width=90, fg_color="#b42318", hover_color="#912018",
                      command=self.on_stop).pack(side="right", padx=4)

        self.image_label = ctk.CTkLabel(self.win, text="")
        self.image_label.pack(fill="both", expand=True, padx=10, pady=4)
        self.image_label.bind("<Button-1>", self.on_click)

        row = ctk.CTkFrame(self.win, fg_color="transparent")
        row.pack(fill="x", padx=10, pady=4)
        self.text_entry = ctk.CTkEntry(row, placeholder_text="输入文本（回车发送）", width=420)
        self.text_entry.pack(side="left", padx=(0, 8))
        self.text_entry.bind("<Return>", lambda _e: self.on_type())
        ctk.CTkButton(row, text="输入文本", width=90, command=self.on_type).pack(side="left", padx=4)
        self.key_entry = ctk.CTkEntry(row, placeholder_text="按键，如 Enter", width=160)
        self.key_entry.pack(side="left", padx=(16, 8))
        self.key_entry.bind("<Return>", lambda _e: self.on_key())
        ctk.CTkButton(row, text="发送按键", width=90, command=self.on_key).pack(side="left", padx=4)

        self.hint = ctk.CTkLabel(
            self.win,
            text="提示：执行中的用例需先暂停；点击画面 = 点击页面，仅用于人工排查/接管。",
            anchor="w", text_color="#888",
        )
        self.hint.pack(fill="x", padx=10, pady=(0, 10))

        self._poll()

    # ── 调度 ─────────────────────────────────────────────────────────
    def _submit(self, coro):
        loop = getattr(self.app, "_loop", None)
        if loop is None or not loop.is_running():
            return None
        try:
            return asyncio.run_coroutine_threadsafe(coro, loop)
        except Exception:  # noqa: BLE001
            logger.debug("submit to agent loop failed", exc_info=True)
            return None

    def _set_status(self, text: str) -> None:
        if self._closed:
            return
        try:
            self.status.configure(text=text)
        except Exception:
            pass

    # ── 截图轮询 ─────────────────────────────────────────────────────
    def _poll(self) -> None:
        if self._closed:
            return
        self._drain_ui_queue()
        agent = getattr(self.app, "_agent", None)
        if agent is None:
            self._set_status("客户端未连接")
        else:
            fut = self._submit(agent.live_screenshot_b64())
            if fut is not None:
                fut.add_done_callback(self._on_shot)

        def _again():
            if not self._closed:
                self._poll_job = self.win.after(self.POLL_MS, self._poll)

        self._poll_job = self.win.after(self.POLL_MS, _again)

    def _drain_ui_queue(self) -> None:
        """在主线程消费后台线程投递的 UI 更新（不做跨线程 Tk 调用）。"""
        while True:
            try:
                kind, value = self._ui_queue.get_nowait()
            except queue.Empty:
                return
            try:
                if kind == "shot":
                    self._render(value)
                elif kind == "status":
                    self._set_status(value)
            except Exception:  # noqa: BLE001
                logger.debug("apply ui update failed", exc_info=True)

    def _post(self, kind: str, value) -> None:
        self._ui_queue.put((kind, value))

    def _on_shot(self, fut) -> None:
        try:
            b64 = fut.result(timeout=0)
        except Exception as exc:  # noqa: BLE001
            self._post("status", f"截图失败：{exc}")
            return
        if not b64:
            self._post("status", "暂无画面（浏览器未启动或页面为空）")
            return
        self._post("shot", b64)

    def _render(self, b64: str) -> None:
        if self._closed:
            return
        try:
            raw = base64.b64decode(b64)
            img = Image.open(io.BytesIO(raw))
            self._img_w, self._img_h = img.size
            scale = min(1.0, self.MAX_W / max(1, self._img_w))
            disp_w, disp_h = int(self._img_w * scale), int(self._img_h * scale)
            self._disp_w, self._disp_h = disp_w, disp_h
            self._ctk_image = ctk.CTkImage(light_image=img, size=(disp_w, disp_h))
            self.image_label.configure(image=self._ctk_image, text="")
            agent = getattr(self.app, "_agent", None)
            bid = getattr(agent, "active_batch_id", None) if agent else None
            running = bool(getattr(agent, "has_active_run", False)) if agent else False
            self._set_status(
                f"批次 #{bid} 执行中" if running and bid else ("自动化执行中" if running else "空闲/可接管")
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("render live screenshot failed: %s", exc)
            self._set_status("截图渲染失败")

    # ── 操作 ─────────────────────────────────────────────────────────
    def on_click(self, event) -> None:
        if not self._img_w or not self._disp_w:
            return
        x = int(round(event.x * self._img_w / self._disp_w))
        y = int(round(event.y * self._img_h / self._disp_h))
        agent = getattr(self.app, "_agent", None)
        if agent is None:
            return
        if getattr(agent, "has_active_run", False):
            self._set_status("自动化用例正在执行，请先点「暂停批次」")
            return
        fut = self._submit(agent.live_click(x, y))
        if fut is not None:
            fut.add_done_callback(lambda f: self._post("status", "已点击" if _safe_result(f) else "点击失败"))

    def on_type(self) -> None:
        text = self.text_entry.get()
        if not text:
            return
        agent = getattr(self.app, "_agent", None)
        if agent is None:
            return
        if getattr(agent, "has_active_run", False):
            self._set_status("自动化用例正在执行，请先点「暂停批次」")
            return
        self.text_entry.delete(0, "end")
        fut = self._submit(agent.live_type(text))
        if fut is not None:
            fut.add_done_callback(lambda f: self._post("status", "已输入" if _safe_result(f) else "输入失败"))

    def on_key(self) -> None:
        key = self.key_entry.get().strip()
        if not key:
            return
        agent = getattr(self.app, "_agent", None)
        if agent is None:
            return
        if getattr(agent, "has_active_run", False):
            self._set_status("自动化用例正在执行，请先点「暂停批次」")
            return
        self.key_entry.delete(0, "end")
        fut = self._submit(agent.live_press(key))
        if fut is not None:
            fut.add_done_callback(lambda f: self._post("status", "已发送按键" if _safe_result(f) else "按键失败"))

    def on_pause(self) -> None:
        self._control("pause")

    def on_stop(self) -> None:
        self._control("stop")

    def _control(self, action: str) -> None:
        agent = getattr(self.app, "_agent", None)
        if agent is None:
            return
        fut = self._submit(agent.request_batch_control(action))
        label = "暂停" if action == "pause" else "停止"
        if fut is not None:
            fut.add_done_callback(lambda f: self._post(
                "status", f"已请求{label}批次" if _safe_result(f) else f"{label}请求失败"
            ))

    def close(self) -> None:
        self._closed = True
        if self._poll_job is not None:
            try:
                self.win.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None
        try:
            self.win.destroy()
        except Exception:
            pass
        self.app._takeover_window = None
