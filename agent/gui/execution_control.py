"""077：客户端独立执行控制窗口。

执行测试用例时自动出现，默认置顶，可最小化到任务栏；
提供暂停 / 继续 / 停止、批次状态与入口（实时画面）。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

try:
    import customtkinter as ctk
    HAS_CTK = True
except Exception:  # pragma: no cover
    ctk = None  # type: ignore
    HAS_CTK = False

logger = logging.getLogger(__name__)


class ExecutionControlWindow:
    """独立执行控制窗口（Toplevel）。由 app._show_execution_control() 创建。"""

    POLL_MS = 800

    def __init__(self, app) -> None:
        if not HAS_CTK:
            raise RuntimeError("customtkinter 未安装")
        self.app = app
        self._closed = False
        self._poll_job = None
        self._last_batch: Optional[int] = None
        self._paused = False
        self._control_result = None  # 后台线程写入，主线程 _refresh 消费

        self.win = ctk.CTkToplevel(app._root)
        self.win.title("VoyanTest Agent — 执行控制")
        self.win.geometry("480x270")
        self.win.minsize(440, 250)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.attributes("-topmost", True)
        self._topmost = True

        title = ctk.CTkLabel(
            self.win, text="测试执行控制",
            font=ctk.CTkFont(size=18, weight="bold"), anchor="w",
        )
        title.pack(fill="x", padx=16, pady=(14, 2))

        self.state_label = ctk.CTkLabel(
            self.win, text="等待执行…", anchor="w", text_color="#888",
        )
        self.state_label.pack(fill="x", padx=16)
        self.batch_label = ctk.CTkLabel(self.win, text="", anchor="w")
        self.batch_label.pack(fill="x", padx=16, pady=(2, 8))

        row = ctk.CTkFrame(self.win, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=6)
        self.pause_btn = ctk.CTkButton(row, text="暂停", width=96, command=lambda: self._control("pause"))
        self.pause_btn.pack(side="left", padx=6)
        self.resume_btn = ctk.CTkButton(row, text="继续", width=96, command=lambda: self._control("resume"))
        self.resume_btn.pack(side="left", padx=6)
        self.stop_btn = ctk.CTkButton(
            row, text="停止", width=96, fg_color="#b42318", hover_color="#912018",
            command=lambda: self._control("stop"),
        )
        self.stop_btn.pack(side="left", padx=6)

        row2 = ctk.CTkFrame(self.win, fg_color="transparent")
        row2.pack(fill="x", padx=12, pady=4)
        ctk.CTkButton(row2, text="实时画面", width=96, command=self.open_takeover).pack(side="left", padx=6)
        self.top_switch = ctk.CTkSwitch(row2, text="置顶", command=self._toggle_topmost)
        self.top_switch.select()
        self.top_switch.pack(side="left", padx=10)
        ctk.CTkButton(row2, text="最小化", width=80, command=self.minimize).pack(side="right", padx=6)

        self.hint = ctk.CTkLabel(
            self.win,
            text="暂停后需等当前用例结束；继续恢复后续用例；停止会取消剩余用例。",
            anchor="w", text_color="#888", wraplength=440, justify="left",
        )
        self.hint.pack(fill="x", padx=16, pady=(4, 10))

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

    def _control(self, action: str) -> None:
        agent = getattr(self.app, "_agent", None)
        if agent is None:
            self.state_label.configure(text="客户端未连接")
            return
        if getattr(agent, "active_batch_id", None) is None:
            self.state_label.configure(text="单用例执行不支持暂停/停止（无批次号）", text_color="#d97706")
            return
        labels = {"pause": "暂停", "resume": "继续", "stop": "停止"}
        self.state_label.configure(text=f"已发送「{labels.get(action, action)}」请求…", text_color="#d97706")
        fut = self._submit(agent.request_batch_control(action))
        if fut is not None:
            def _done(f):
                try:
                    ok = bool(f.result())
                except Exception:  # noqa: BLE001
                    ok = False
                # 不跨线程调 Tk：只记录结果，由主线程 800ms 轮询消费
                self._control_result = (action, ok)

            fut.add_done_callback(_done)

    def _safe_after(self, fn) -> None:
        try:
            self.win.after(0, fn)
        except Exception:  # noqa: BLE001
            pass

    def _toggle_topmost(self) -> None:
        self._topmost = bool(self.top_switch.get())
        try:
            self.win.attributes("-topmost", self._topmost)
        except Exception:  # noqa: BLE001
            pass

    def minimize(self) -> None:
        try:
            self.win.iconify()
        except Exception:  # noqa: BLE001
            pass

    def open_takeover(self) -> None:
        try:
            self.app._show_takeover_window()
        except Exception:  # noqa: BLE001
            logger.debug("open takeover failed", exc_info=True)

    # ── 状态刷新 ─────────────────────────────────────────────────────
    def _poll(self) -> None:
        if self._closed:
            return
        self._refresh()
        try:
            self._poll_job = self.win.after(self.POLL_MS, self._poll)
        except Exception:  # noqa: BLE001
            self._poll_job = None

    def _refresh(self) -> None:
        try:
            pending = self._control_result
            self._control_result = None
            if pending is not None:
                action, ok = pending
                if ok and action in ("pause", "stop"):
                    self._paused = True
                elif ok and action == "resume":
                    self._paused = False
        except Exception:  # noqa: BLE001
            pass
        agent = getattr(self.app, "_agent", None)
        if agent is None:
            self.state_label.configure(text="客户端未连接", text_color="#b42318")
            for b in (self.pause_btn, self.resume_btn, self.stop_btn):
                b.configure(state="disabled")
            return
        batch_id = getattr(agent, "active_batch_id", None)
        if not getattr(agent, "has_active_run", False) and not batch_id:
            # 执行结束后不要残留“已暂停”状态
            self._paused = False
        if batch_id:
            self._last_batch = batch_id
            self.batch_label.configure(text=f"批次 #{batch_id}")
        if self._paused:
            self.state_label.configure(text="已暂停（当前用例结束后不再继续）", text_color="#d97706")
            self.pause_btn.configure(state="disabled")
            self.resume_btn.configure(state="normal")
            self.stop_btn.configure(state="normal")
        elif getattr(agent, "has_active_run", False):
            self.state_label.configure(text="正在执行用例…", text_color="#16a34a")
            self.pause_btn.configure(state="normal")
            self.resume_btn.configure(state="disabled")
            self.stop_btn.configure(state="normal")
        elif self._last_batch:
            self.state_label.configure(text="批次已结束（等待下一次执行）", text_color="#888")
            self.pause_btn.configure(state="disabled")
            self.resume_btn.configure(state="disabled")
            self.stop_btn.configure(state="disabled")
        else:
            self.state_label.configure(text="等待执行…", text_color="#888")
            self.pause_btn.configure(state="disabled")
            self.resume_btn.configure(state="disabled")
            self.stop_btn.configure(state="disabled")

    def show(self) -> None:
        try:
            self.win.deiconify()
            self.win.lift()
            if self._topmost:
                self.win.attributes("-topmost", True)
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        self._closed = True
        if self._poll_job:
            try:
                self.win.after_cancel(self._poll_job)
            except Exception:  # noqa: BLE001
                pass
        try:
            self.win.destroy()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.app._exec_window = None
        except Exception:  # noqa: BLE001
            pass
