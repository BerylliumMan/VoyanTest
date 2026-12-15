"""Agent client core — AgentClient class with callback hooks, without GUI/CLI entry point."""

import asyncio
import base64
import contextlib
import json
import logging
import os
import platform
import re
import signal
import socket
import sys
import time
import uuid
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qsl

import websockets

_base_dir = os.path.dirname(os.path.dirname(__file__)) if not getattr(sys, 'frozen', False) else os.path.dirname(sys.executable)
project_root = os.path.abspath(_base_dir)
sys.path.insert(0, project_root)

from agent.models import (
    AgentRegistration, WSMessage, WSMessageType,
    StepResultPayload, SnapshotPayload,
    ApiRequestPayload, API_RESPONSE_MAX_BYTES, CAP_API_TEST,
)

logger = logging.getLogger("agent.client")

_JSON_CONTENT_TYPE = "application/json"


def _resolve_mcp_tool(action: str) -> str:
    """将 action 名解析为 MCP 工具名（共享 core.mcp_args.TOOL_MAP，避免两端漂移）。"""
    from core.mcp_args import resolve_mcp_tool
    return resolve_mcp_tool(action or "")


def _mask_api_headers(headers) -> dict:
    """API 日志脱敏：与服务器共用 core.api_runner.variables.mask_headers。"""
    from core.api_runner.variables import mask_headers
    masked = mask_headers(dict(headers or {}))
    return masked if isinstance(masked, dict) else {}


def _create_api_http_client(*, verify_ssl: bool = True, follow_redirects: bool = True):
    """创建 API 执行用 httpx 客户端（测试 monkeypatch 本工厂注入 MockTransport）。"""
    import httpx
    return httpx.AsyncClient(verify=verify_ssl, follow_redirects=follow_redirects)


def _api_timeout_seconds(timeout_ms) -> float:
    """毫秒 → 秒；钳制范围与 core.api_runner.request_builder 一致。"""
    from core.api_runner.request_builder import (
        DEFAULT_TIMEOUT_MS, TIMEOUT_MAX_MS, TIMEOUT_MIN_MS,
    )
    try:
        value = int(timeout_ms)
    except (TypeError, ValueError):
        value = DEFAULT_TIMEOUT_MS
    return max(TIMEOUT_MIN_MS, min(TIMEOUT_MAX_MS, value)) / 1000.0


def _api_body_kwargs(body) -> dict:
    """body.type → httpx 参数（语义对齐 request_builder._build_body）。"""
    body = body or {}
    body_type = str(body.get("type") or "none")
    if body_type == "none":
        return {}
    content = body.get("content")
    text = "" if content is None else str(content)
    if body_type == "form":
        return {"data": dict(parse_qsl(text, keep_blank_values=True))}
    return {"content": text}


def _api_response_payload(resp, started: float) -> dict:
    """httpx.Response → 契约 §4 api_response payload（超限截断并置 truncated）。"""
    raw = resp.content
    truncated = len(raw) > API_RESPONSE_MAX_BYTES
    if truncated:
        body_text = raw[:API_RESPONSE_MAX_BYTES].decode(
            resp.encoding or "utf-8", errors="replace"
        )
    else:
        body_text = resp.text
    return {
        "success": True,
        "status": resp.status_code,
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "size": len(raw),
        "headers": dict(resp.headers),
        "body": body_text,
        "truncated": truncated,
        "error": None,
    }


def _api_error_payload(started: float, error: str) -> dict:
    """异常路径的 api_response payload（字段与成功路径同形状）。"""
    return {
        "success": False,
        "status": None,
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "size": 0,
        "headers": {},
        "body": "",
        "truncated": False,
        "error": error,
    }


def _api_error_label(exc: Exception) -> str:
    """httpx 异常 → 可读标签（措辞对齐 core/api_runner/runner.py）。"""
    import httpx
    name = type(exc).__name__
    if isinstance(exc, httpx.ConnectError):
        return f"连接失败 ({name})"
    if isinstance(exc, httpx.TimeoutException):
        return f"超时 ({name})"
    return f"请求异常 ({name}): {exc}"


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, target_host: str, target_port: int) -> None:
    """TCP proxy: forward all data from a connected client to the target host:port."""
    try:
        remote_r, remote_w = await asyncio.open_connection(target_host, target_port)
        async def forward(src, dst):
            try:
                while True:
                    data = await src.read(65536)
                    if not data:
                        break
                    dst.write(data)
                    await dst.drain()
            except (ConnectionError, OSError):
                pass
            finally:
                try:
                    dst.close()
                except Exception:
                    pass
        await asyncio.gather(
            forward(reader, remote_w),
            forward(remote_r, writer),
        )
    except (ConnectionError, OSError) as exc:
        logger.warning("CDP proxy pipe failed: %s", exc)
    finally:
        try:
            writer.close()
        except Exception:
            pass


def translate_compiled_script_error(err_s: str) -> str:
    """078：把 Playwright 定位错误翻译为可读诊断（供固化脚本失败上报）。"""
    import re as _re

    strict = _re.search(
        r"strict mode violation.*?resolved to (\d+) elements", err_s, _re.S | _re.I
    )
    if strict:
        return (
            f"元素定位不唯一：匹配到 {strict.group(1)} 个元素。"
            "请使用 role+name/exact、限定容器范围或精确文本重新录制。"
            f"（原始错误：{err_s[:240]}）"
        )
    if _re.search(
        r"Timeout .*?exceeded.*?waiting for (?:locator|selector)", err_s, _re.S | _re.I
    ):
        return (
            "未找到可操作元素（0 个匹配或元素不可见/未就绪）。"
            f"（原始错误：{err_s[:240]}）"
        )
    return err_s


class AgentClient:
    """WebSocket-based agent. Receives tool calls from server, executes via local MCP."""

    def __init__(self, server_url: str, agent_name: str = None, headless: bool = False,
                 username: str = None, password: str = None,
                 on_status_change: Optional[Callable[[str], None]] = None,
                 on_log: Optional[Callable[[str, str], None]] = None,
                 *,
                 labels: Optional[list[str]] = None,
                 node_name: str = "",
                 instance_index: int = 0,
                 instance_count: int = 1):
        self.server_url = server_url.rstrip('/')
        self.agent_name = agent_name or f"Agent-{uuid.uuid4().hex[:8]}"
        self.agent_id: Optional[str] = self.agent_name
        self.hostname = platform.node()
        self.ip_address = self._local_ip()
        self.running = False
        self._ws: Optional[websockets.WebSocketClientProtocol] = None
        self._headless = headless
        self._username = username
        self._password = password
        # 075：能力与资源上报
        self._labels = sorted({str(x).strip() for x in (labels or []) if str(x).strip()})
        self._node_name = node_name or self.agent_name
        self._instance_index = int(instance_index)
        self._instance_count = int(instance_count)
        self._session_id: Optional[str] = None
        # 077：当前执行的批次（供客户端界面暂停/停止）
        self._active_batch_id: Optional[int] = None

        self._mcp_process = None
        self._mcp_stdin = None
        self._mcp_stdout = None
        self._mcp_req_id = 0
        # 093：MCP stdio 请求-响应互斥锁（live 截图/接管与批次动作可能并发，避免响应串号）
        self._mcp_io_lock = asyncio.Lock()

        # Hybrid / shared-CDP execution Chromium (separate from recording)
        self._exec_chrome_process = None
        self._exec_chrome_user_data = None
        self._exec_cdp_http = None  # e.g. http://127.0.0.1:9222

        # CDP Chrome recording state
        self._chrome_process = None
        self._chrome_user_data_dir = None
        self._proxy_server = None
        self._cdp_url = None
        self._is_recording = False

        # Callback hooks
        self._on_status_change = on_status_change
        self._on_log = on_log
        # Active run for fire-and-forget RUN_LOG forwarding to server
        self._active_run_id: Optional[str] = None
        self._active_step_order: Optional[int] = None
        self._active_backend: Optional[str] = None
        self._cancel_requested: bool = False

    # Mid-run: closing the browser must abort the case (do not auto-relaunch).
    BROWSER_CLOSED_USER_MSG = "浏览器已关闭，用例执行已中断"
    BROWSER_CLOSED_SNAPSHOT_MARK = "(browser closed by user)"
    # Playwright MCP snapshots after login can exceed asyncio's default 64KiB line limit.
    MCP_STDOUT_LIMIT = 16 * 1024 * 1024
    # Snapshot text truncation for LLM prompts: 8000 chars loses dialog/tree
    # nodes on large pages; 24000 keeps overlays while bounding token cost.
    SNAPSHOT_TEXT_LIMIT = 24000

    # ---- callback helpers ----

    def _emit_status(self, status: str) -> None:
        """发出状态变更通知。调用 logger 并触发 on_status_change 回调。"""
        logger.info("Agent status: %s", status)
        if self._on_status_change:
            try:
                self._on_status_change(status)
            except Exception:
                logger.warning("on_status_change callback failed", exc_info=True)

    def _emit_log(self, level: str, message: str) -> None:
        """发出日志消息。调用 logger、on_log，并在有活跃 run 时回传 RUN_LOG。"""
        log_func = getattr(logger, level, logger.info)
        log_func(message)
        if self._on_log:
            try:
                self._on_log(level, message)
            except Exception:
                logger.warning("on_log callback failed", exc_info=True)
        self._schedule_run_log(level, message)

    def _schedule_run_log(self, level: str, message: str) -> None:
        """Fire-and-forget RUN_LOG to server when a run is active."""
        run_id = self._active_run_id
        if not run_id or not self._ws or not message:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        try:
            loop.create_task(self._forward_run_log(level, message))
        except Exception:
            logger.debug("schedule RUN_LOG failed", exc_info=True)

    async def _forward_run_log(self, level: str, message: str) -> None:
        run_id = self._active_run_id
        if not run_id:
            return
        payload = {
            "level": level,
            "message": message,
            "backend": self._active_backend or "playwright_mcp",
        }
        if self._active_step_order is not None:
            payload["step_order"] = self._active_step_order
        try:
            await self._send(WSMessageType.RUN_LOG, run_id, payload)
        except Exception:
            logger.debug("forward RUN_LOG failed", exc_info=True)

    def _log_info(self, msg: str) -> None:
        self._emit_log("info", msg)

    def _log_debug(self, msg: str) -> None:
        self._emit_log("debug", msg)

    def _log_warning(self, msg: str) -> None:
        self._emit_log("warning", msg)

    def _log_error(self, msg: str) -> None:
        self._emit_log("error", msg)

    # ---- network helpers ----

    @staticmethod
    def _local_ip() -> str:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except Exception as exc:
            logger.warning(f"Failed to detect local IP, using 127.0.0.1: {exc}")
            return "127.0.0.1"

    # ---- auth ----

    async def _login(self):
        self._emit_status('connecting')

        if not self._username or not self._password:
            self._log_info("No credentials provided — connecting without authentication")
            self._emit_status('connected')
            return

        import httpx
        http_url = self.server_url.replace("ws://", "http://").replace("wss://", "https://")
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.post(
                    f"{http_url}/api/auth/login",
                    json={"username": self._username, "password": self._password},
                )
                if resp.status_code != 200:
                    self._log_error(f"Login failed (HTTP {resp.status_code}): {resp.text}")
                    self._emit_status('error')
                    return
                sid = resp.cookies.get("session_id") or (resp.json().get("session_id") if resp.text.startswith("{") else None)
                if isinstance(sid, str) and sid.strip():
                    self._session_id = sid
                    self._log_info(f"Authenticated as {self._username}")
                    self._emit_status('connected')
                else:
                    self._log_warning(f"Login succeeded but no session_id cookie received (got: {sid!r})")
                    self._emit_status('error')
        except Exception as e:
            self._log_warning(f"Login request failed (server may not require auth): {e}")
            self._emit_status('error')

    # ---- lifecycle ----

    async def start(self):
        # Step 1: authenticate
        await self._login()

        ws_url = self.server_url.replace("http://", "ws://").rstrip('/')
        uri = f"{ws_url}/api/agents/ws/{self.agent_name}"

        # Pass session_id via Cookie header (primary) and query param (fallback for websockets lib)
        ws_headers = {}
        if self._session_id:
            ws_headers["Cookie"] = f"session_id={self._session_id}"
            uri += f"?token={self._session_id}"

        logger.info(f"Connecting to {uri} ...")
        self._log_info(f"Connecting to server...")
        self._emit_status('connecting')
        hb_task = None  # 防止 finally 中 UnboundLocalError
        try:
            async with websockets.connect(uri, ping_interval=30, ping_timeout=10,
                                          additional_headers=ws_headers) as ws:
                self._ws = ws
                self.running = True
                await self._send_registration()
                logger.info(f"Connected as {self.agent_name}")
                self._log_info(f"Connected as {self.agent_name}")
                self._log_info(
                    "Agent features: cdp-recover-v2 "
                    "(startup recover; mid-run browser close aborts case)"
                )
                self._emit_status('connected')

                # 定期心跳任务（独立于消息接收，确保执行中也能保持在线）
                async def _periodic_heartbeat():
                    while self.running:
                        await asyncio.sleep(30)
                        try:
                            await self._send_heartbeat()
                        except Exception:
                            break

                hb_task = asyncio.create_task(_periodic_heartbeat())

                while self.running:
                    try:
                        msg = await asyncio.wait_for(ws.recv(), timeout=120)
                        logger.debug(f"WS recv: {msg[:200]}...")
                        await self._handle_message(json.loads(msg))
                    except asyncio.TimeoutError:
                        await self._send_heartbeat()
                    except websockets.ConnectionClosed:
                        logger.warning("Connection closed by server")
                        self._log_warning("Connection closed by server")
                        self._emit_status('disconnected')
                        break
                    except Exception as exc:
                        logger.error(f"Message handler error: {exc}", exc_info=True)
                        self._log_error(f"Message handler error: {exc}")
                        self._emit_status('error')
        except Exception as e:
            logger.error(f"Connection failed: {e}")
            self._log_error(f"Connection failed: {e}")
            self._emit_status('error')
        finally:
            if hb_task is not None:
                hb_task.cancel()
            await self._stop_mcp()
            self.running = False

    async def run_forever(self) -> None:
        """断线自动重连：服务端重启/网络抖动后自动回来（stop() 或 Ctrl+C 才退出）。

        2026-09-30 修复：此前 main() 里只 asyncio.run(agent.start()) **跑一次**，
        连接被服务端关闭后进程直接结束（实测服务端重启后客户端不再上线）。
        """
        backoff = 3.0
        while not getattr(self, "_stopped", False):
            try:
                await self.start()
                backoff = 3.0  # 成功连上过 → 重置退避
            except KeyboardInterrupt:
                break
            except Exception as exc:  # noqa: BLE001 - 任何异常都重试
                logger.warning("连接异常（%s），%.0fs 后重连", exc, backoff)
            if getattr(self, "_stopped", False):
                break
            self._emit_status('reconnecting')
            self._log_info(f"Connection lost — reconnecting in {int(backoff)}s ...")
            try:
                await asyncio.sleep(backoff)
            except asyncio.CancelledError:
                break
            backoff = min(backoff * 2, 30.0)

    async def stop(self):
        self._stopped = True
        self.running = False
        if self._ws:
            await self._ws.close()

    # ---- MCP subprocess management ----

    def _resolve_chrome_exe(self) -> Optional[str]:
        """Locate Chromium/Chrome binary for MCP or shared CDP launch."""
        _pkg_root = (
            os.path.dirname(sys.executable)
            if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.dirname(__file__))
        )
        _search_roots = [_pkg_root]
        if getattr(sys, "frozen", False):
            _search_roots.append(os.path.dirname(_pkg_root))

        if sys.platform == "win32":
            for _root in _search_roots:
                for _name in ["chromium/chrome-win64/chrome.exe", "chrome-win64/chrome.exe"]:
                    _candidate = os.path.join(_root, _name)
                    if os.path.isfile(_candidate):
                        return _candidate
            for _p in [
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            ]:
                if os.path.isfile(_p):
                    return _p

        playwright_browsers = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""))
        if not playwright_browsers.is_dir():
            playwright_browsers = Path.home() / ".cache" / "ms-playwright"
        if not playwright_browsers.is_dir():
            playwright_browsers = Path.home() / "AppData" / "Local" / "ms-playwright"
        for _pat in ["chrome-linux64/chrome", "chrome-linux/chrome", "chrome-win64/chrome.exe"]:
            _cd = (
                sorted(playwright_browsers.glob(f"chromium-*/{_pat}"))
                if playwright_browsers.is_dir()
                else []
            )
            if _cd:
                return str(_cd[-1])

        for _p in [
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
            "/usr/bin/google-chrome",
            "/usr/bin/google-chrome-stable",
            "/snap/bin/chromium",
        ]:
            if os.path.isfile(_p):
                return _p
        return None

    async def _start_exec_chrome_cdp(self) -> str:
        """Launch Chromium with remote debugging for shared-CDP MCP sessions.

        Returns HTTP CDP endpoint ``http://127.0.0.1:PORT``.
        """
        await self._stop_exec_chrome()
        _chrome_exe = self._resolve_chrome_exe()
        if not _chrome_exe:
            raise RuntimeError("Chrome binary not found for hybrid CDP")

        import tempfile

        user_data_dir = tempfile.mkdtemp(prefix="voyan_exec_cdp_")
        proc_kwargs: dict = {
            "stdout": asyncio.subprocess.DEVNULL,
            "stderr": asyncio.subprocess.DEVNULL,
        }
        if sys.platform != "win32":
            proc_kwargs["preexec_fn"] = os.setsid

        chrome_args = [
            _chrome_exe,
            "--remote-debugging-port=0",
            f"--user-data-dir={user_data_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--no-sandbox",
            "--disable-gpu",
            "--disable-popup-blocking",
            "--disable-features=ChromeWhatsNewUI,ChromeWhatsNew",
            "--disable-sync",
            "--disable-background-networking",
            "--disable-default-apps",
            "--disable-extensions",
        ]
        if self._headless:
            chrome_args.append("--headless=new")
        else:
            chrome_args.append("--start-maximized")

        self._exec_chrome_user_data = user_data_dir
        # 025-ref-click 前置修复: 新版 Chromium 可能不写 DevToolsActivePort 文件，
        # 改为并行监听 stderr 的 "DevTools listening on ws://host:PORT" 行。
        stderr_reader = asyncio.subprocess.PIPE
        proc_kwargs["stderr"] = stderr_reader

        self._exec_chrome_process = await asyncio.create_subprocess_exec(
            *chrome_args, **proc_kwargs
        )

        async def _read_devtools_port(proc) -> int | None:
            try:
                while True:
                    raw = await proc.stderr.readline()
                    if not raw:
                        return None
                    line = raw.decode("utf-8", "ignore")
                    m = re.search(r"DevTools listening on ws://[\d.]+:(\d+)", line)
                    if m:
                        return int(m.group(1))
            except Exception:
                return None

        active_port_file = os.path.join(user_data_dir, "DevToolsActivePort")
        actual_port = None
        stderr_task = asyncio.ensure_future(_read_devtools_port(self._exec_chrome_process))
        for _ in range(120):
            await asyncio.sleep(0.25)
            if stderr_task.done() and stderr_task.result() is not None:
                actual_port = stderr_task.result()
                break
            try:
                with open(active_port_file) as f:
                    actual_port = int(f.readline().strip())
                break
            except (OSError, ValueError):
                continue
        if actual_port is None and not stderr_task.done():
            # 最后再等一拍 stderr 结果
            try:
                actual_port = await asyncio.wait_for(
                    asyncio.shield(stderr_task), timeout=5
                )
            except (asyncio.TimeoutError, Exception):
                actual_port = None
        if actual_port is None:
            stderr_task.cancel()
            raise RuntimeError("Exec Chrome did not expose a debugging port in time")
        if self._exec_chrome_process.returncode is not None:
            raise RuntimeError(
                f"Exec Chrome exited early code={self._exec_chrome_process.returncode}"
            )

        self._exec_cdp_http = f"http://127.0.0.1:{actual_port}"
        self._log_info(f"Hybrid CDP Chromium ready: {self._exec_cdp_http}")
        return self._exec_cdp_http

    async def _stop_exec_chrome(self) -> None:
        proc = self._exec_chrome_process
        self._exec_chrome_process = None
        self._exec_cdp_http = None
        if proc is not None:
            try:
                if sys.platform != "win32" and proc.pid:
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                    except Exception:
                        proc.terminate()
                else:
                    proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        ud = self._exec_chrome_user_data
        self._exec_chrome_user_data = None
        if ud:
            try:
                import shutil

                shutil.rmtree(ud, ignore_errors=True)
            except Exception:
                pass

    async def _is_exec_cdp_alive(self) -> bool:
        """Probe hybrid Chromium CDP; False if process exited or port refused."""
        http = self._exec_cdp_http
        if not http:
            return False
        proc = self._exec_chrome_process
        if proc is not None and proc.returncode is not None:
            self._log_warning(
                f"Hybrid Chromium already exited code={proc.returncode}"
            )
            self._exec_cdp_http = None
            return False

        # Parse host/port for a cheap TCP probe (works when HTTP hangs oddly on Windows)
        host, port = "127.0.0.1", None
        try:
            from urllib.parse import urlparse

            parsed = urlparse(http)
            host = parsed.hostname or "127.0.0.1"
            port = int(parsed.port or 0) or None
        except Exception:
            port = None

        def _probe() -> bool:
            import socket
            import urllib.error
            import urllib.request

            if port:
                try:
                    with socket.create_connection((host, port), timeout=1.5):
                        pass
                except OSError:
                    return False
            try:
                with urllib.request.urlopen(
                    f"{http.rstrip('/')}/json/version", timeout=2
                ) as resp:
                    return 200 <= getattr(resp, "status", 200) < 300
            except (urllib.error.URLError, TimeoutError, OSError):
                return False

        try:
            ok = await asyncio.to_thread(_probe)
        except Exception:
            ok = False
        if not ok:
            # Stale URL after user closed the window — clear so next check is honest
            self._exec_cdp_http = None
        return ok

    @staticmethod
    def _looks_like_dead_browser(err_text: str) -> bool:
        """True when MCP/browser session itself is dead — not ordinary page navigation errors.

        ``net::ERR_NAME_NOT_RESOLVED`` / SSL / timeout 等是页面打不开，浏览器与 MCP
        仍可用，必须保留会话以便失败截图与后续 observe。
        """
        low = (err_text or "").lower()
        # 页面导航网络错误 ≠ 浏览器挂了（否则失败截图前 MCP 已被杀掉）
        if "net::err_" in low:
            nav_noise = (
                "err_name_not_resolved",
                "err_connection_timed_out",
                "err_connection_refused",  # 目标站拒绝，非 CDP
                "err_address_unreachable",
                "err_internet_disconnected",
                "err_connection_reset",
                "err_connection_closed",
                "err_ssl_",
                "err_cert_",
                "err_timed_out",
                "err_aborted",
                "err_blocked_by",
                "err_empty_response",
                "err_http_response",
                "err_too_many_redirects",
                "err_invalid_url",
                "err_failed",
            )
            if any(k in low for k in nav_noise) or "navigating to" in low:
                return False
        keys = (
            "econnrefused",
            "websocket url",
            "initializeserver",
            "target closed",
            "browser has been closed",
            "browser closed",
            "connect failed",
            "connection refused",
            "cdp",
            "chromium has crashed",
            "mcp tool call timed out",
            "mcp stdout closed",
            "mcp empty response",
            "no response",
            "page not available",
            "snapshot timeout",
            "snapshot unavailable",
            "browser closed by user",
        )
        return any(k in low for k in keys)

    def _mcp_process_alive(self) -> bool:
        proc = self._mcp_process
        if proc is None:
            return False
        return proc.returncode is None

    async def _invalidate_mcp_session(self, why: str = "") -> None:
        """Drop a dead/desynced MCP session so the next call starts fresh.

        Important: do **not** kill the hybrid shared Chromium here. Login and
        other full-page navigations often briefly desync MCP; closing Chrome
        would wipe the session and leave about:blank for the next snapshot.
        """
        if why:
            self._log_warning(f"Invalidating MCP session: {why}")
        self._mcp_caps_cache = None  # 032 US6：会话重建后重探工具表
        try:
            await self._stop_mcp(close_exec_chrome=False)
        except Exception as exc:
            self._log_warning(f"MCP invalidate stop failed: {exc}")

    async def _ensure_mcp_session(
        self, *, shared_cdp: bool, reuse_existing: bool = False
    ) -> None:
        """Start MCP or restart if the reused browser/CDP session is dead.

        ``reuse_existing``: keep the current browser/page (OTA / Bridge run_start).
        Do not treat "no hybrid CDP yet" as a reason to launch a blank Chromium
        when the plain MCP session is still healthy.
        """
        if not self._mcp_process_alive():
            if self._mcp_process is not None:
                self._log_warning(
                    f"MCP process already exited code={self._mcp_process.returncode} — restarting"
                )
                await self._invalidate_mcp_session("process exited")
            # Dead session: if reuse was requested but only plain MCP existed,
            # prefer plain restart over a brand-new hybrid CDP (page already lost).
            start_shared = shared_cdp
            if reuse_existing and shared_cdp and not self._exec_cdp_http:
                start_shared = False
                self._log_warning(
                    "reuse existing browser requested but session dead — "
                    "restarting MCP without new Hybrid CDP (page state lost)"
                )
            await self._start_mcp(
                shared_cdp=start_shared, keep_existing_browsers=reuse_existing
            )
            return

        self._log_info("Reusing existing MCP subprocess (browser stays open)")
        need_restart = False
        reason = ""

        # Switching into hybrid (or Chrome closed) while MCP still running
        if shared_cdp:
            if not await self._is_exec_cdp_alive():
                if reuse_existing:
                    # Keep current MCP page — do NOT launch a new Hybrid CDP Chromium
                    self._log_info(
                        "reuse existing browser "
                        "(skip new Hybrid CDP Chromium)"
                    )
                else:
                    need_restart = True
                    reason = "hybrid CDP browser closed or unreachable"
        elif self._exec_chrome_process is not None:
            # Leftover hybrid Chrome state while now on plain MCP
            if self._exec_chrome_process.returncode is not None:
                self._exec_cdp_http = None

        if not need_restart:
            try:
                snap = await asyncio.wait_for(
                    self._mcp_call_tool("snapshot", "", ""), timeout=8
                )
                snap_err = str(snap.get("error") or snap.get("text") or "")
                # Empty / unavailable snapshots after user closed the window
                bad_text = (
                    not snap.get("success")
                    or self._looks_like_dead_browser(snap_err)
                    or "(page not available)" in snap_err
                    or "(snapshot" in snap_err
                )
                if bad_text:
                    need_restart = True
                    reason = (
                        "MCP snapshot failed: "
                        + (snap_err or "empty/unavailable")[:160]
                    )
            except Exception as exc:
                need_restart = True
                reason = f"MCP not responding: {exc}"

        if need_restart:
            self._log_warning(f"Existing browser session unusable ({reason}) — restarting")
            await self._invalidate_mcp_session(reason)
            start_shared = shared_cdp
            if reuse_existing and shared_cdp and not await self._is_exec_cdp_alive():
                # Avoid blank Hybrid CDP when the prior page is already gone
                start_shared = bool(self._exec_cdp_http)
            await self._start_mcp(shared_cdp=start_shared)

    async def _restart_mcp_for_dead_browser(self, *, shared_cdp: bool, why: str) -> None:
        self._log_warning(f"{why} — restarting MCP+browser")
        await self._invalidate_mcp_session(why)
        await self._start_mcp(shared_cdp=shared_cdp)

    def _run_in_progress(self) -> bool:
        return bool(self._active_run_id)

    async def _abort_run_for_closed_browser(self, why: str) -> str:
        """Stop MCP without relaunching; return the user-facing abort error."""
        self._log_warning(f"{why} — aborting run (browser closed by user)")
        try:
            await self._invalidate_mcp_session(why)
        except Exception as exc:
            self._log_warning(f"MCP cleanup after browser close failed: {exc}")
        return self.BROWSER_CLOSED_USER_MSG

    @staticmethod
    def _looks_like_mcp_protocol_glitch(err_text: str) -> bool:
        """True for oversized MCP JSON lines / pipe parse errors (browser still OK)."""
        low = (err_text or "").lower()
        return any(
            k in low
            for k in (
                "chunk is longer than limit",
                "separator is found",
                "limit overran",
                "line too long",
            )
        )

    async def _recover_mcp_keeping_chrome(self, why: str) -> bool:
        """Restart MCP only when hybrid CDP Chromium is still alive. Return True if ready."""
        shared = bool(self._exec_cdp_http)
        cdp_ok = shared and await self._is_exec_cdp_alive()
        if not cdp_ok and shared:
            self._log_warning(f"{why} — hybrid CDP also dead; cannot recover MCP alone")
            return False
        if not shared and not cdp_ok:
            # Plain MCP owns the browser — a dead process usually means browser gone
            return False
        self._log_warning(f"{why} — restarting MCP (shared Chromium kept={cdp_ok or shared})")
        try:
            if self._mcp_process_alive() or self._mcp_process is not None:
                await self._invalidate_mcp_session(why)
            await self._start_mcp(shared_cdp=bool(shared or cdp_ok))
            return self._mcp_process_alive()
        except Exception as exc:
            self._log_warning(f"MCP recover failed: {exc}")
            return False

    async def _start_mcp(
        self, *, shared_cdp: bool = False, keep_existing_browsers: bool = False
    ):
        # 安全：绝不按进程名全局 pkill（会误杀用户本机 Chrome / 其他 Agent）。
        # 只清理自己启动的子进程；残留浏览器由独立 --user-data-dir 隔离。
        if not keep_existing_browsers and self._mcp_process is not None:
            self._log_info("Reusing/restarting own MCP process; not killing system browsers")
        if self._mcp_process:
            self._log_info("Stopping previous MCP before starting new one")
            # Keep hybrid Chromium across MCP restarts
            await self._stop_mcp(close_exec_chrome=False)

        if not shared_cdp:
            # Plain MCP launches its own browser; drop leftover hybrid Chrome
            await self._stop_exec_chrome()

        cdp_endpoint = None
        if shared_cdp:
            if self._exec_cdp_http and await self._is_exec_cdp_alive():
                cdp_endpoint = self._exec_cdp_http
                self._log_info(f"Reusing hybrid CDP Chromium: {cdp_endpoint}")
            else:
                cdp_endpoint = await self._start_exec_chrome_cdp()
            self._log_info(
                f"Starting MCP attached to shared CDP headless={self._headless}"
            )
        else:
            self._log_info(f"Starting MCP: chromium headless={self._headless}")

        # 确定包根目录（exe 同级）
        _pkg_root = (
            os.path.dirname(sys.executable)
            if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.dirname(__file__))
        )
        _search_roots = [_pkg_root]
        if getattr(sys, "frozen", False):
            _search_roots.append(os.path.dirname(_pkg_root))

        _node_exe = os.path.join(_pkg_root, "node.exe")
        if not os.path.isfile(_node_exe):
            _node_exe = "node"

        _cli_js = ""
        for _root in _search_roots:
            _candidate = os.path.join(
                _root, "node_modules", "@playwright", "mcp", "cli.js"
            )
            if os.path.isfile(_candidate):
                _cli_js = _candidate
                break
        if not _cli_js or not os.path.isfile(_cli_js):
            raise RuntimeError(
                f"@playwright/mcp CLI not found. "
                f"Searched in: {[os.path.join(r, 'node_modules', '@playwright', 'mcp', 'cli.js') for r in _search_roots]}"
            )

        args = [
            _node_exe, _cli_js, "--browser=chromium",
            "--allow-unrestricted-file-access",
            # B1：vision（截图/鼠标系）+ devtools（highlight/视频/追踪）+ pdf
            "--caps=vision,pdf,devtools,network,storage,testing",
        ]

        if cdp_endpoint:
            args.extend(["--cdp-endpoint", cdp_endpoint])
        else:
            _chrome_exe = self._resolve_chrome_exe()
            if _chrome_exe and os.path.isfile(_chrome_exe):
                args.extend(["--executable-path", _chrome_exe])
                self._log_info(f"Using Chromium: {_chrome_exe}")

            import json as _json
            import tempfile as _tempfile

            # Always pass launchOptions so target=_blank / window.open are not
            # blocked by Chromium's popup blocker under automation clicks.
            _launch_args = ["--disable-popup-blocking"]
            _cfg: dict = {
                "browser": {
                    "launchOptions": {"args": _launch_args},
                }
            }
            if self._headless:
                args.append("--headless")
                args.extend(["--viewport-size", "1920x1080"])
            else:
                _launch_args.append("--start-maximized")
                _cfg["browser"]["contextOptions"] = {"viewport": None}
            _cfg_path = os.path.join(
                _tempfile.gettempdir(), f"voyantest-mcp-{os.getpid()}.json"
            )
            with open(_cfg_path, "w", encoding="utf-8") as _f:
                _json.dump(_cfg, _f)
            args.extend(["--config", _cfg_path])
            self._mcp_config_path = _cfg_path
            args.append("--isolated")

        import subprocess as _sp

        proc_kwargs = dict(
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=self.MCP_STDOUT_LIMIT,
        )
        if sys.platform == "win32":
            proc_kwargs["creationflags"] = _sp.CREATE_NO_WINDOW
        else:
            proc_kwargs["preexec_fn"] = os.setsid
        self._mcp_process = await asyncio.create_subprocess_exec(*args, **proc_kwargs)
        self._mcp_stdin = self._mcp_process.stdin
        self._mcp_stdout = self._mcp_process.stdout
        asyncio.create_task(self._pipe_stderr())

        init_resp = await self._mcp_request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "agent-client", "version": "1.0"},
        }, timeout=60)
        if not init_resp:
            # Try to capture stderr for diagnosis
            stderr_text = ""
            try:
                if self._mcp_process.stderr:
                    stderr_text = (await asyncio.wait_for(self._mcp_process.stderr.read(), timeout=2)).decode(errors='replace')
            except Exception:
                pass
            logger.error(f"MCP initialize failed — no response. stderr: {stderr_text[:500]}")
            self._log_error(f"MCP initialize failed: {stderr_text[:200]}")
            raise RuntimeError("MCP subprocess failed to initialize")
        self._log_info("MCP initialized")

        async with self._mcp_io_lock:
            await self._mcp_notify("notifications/initialized")
        self._log_info("MCP subprocess ready (browser started)")

    async def _stop_mcp(self, *, close_exec_chrome: bool = True):
        self._mcp_caps_cache = None  # 032 US6：MCP 停止后清空能力缓存
        if self._mcp_process:
            pid = self._mcp_process.pid
            # 1. Close stdin → MCP 检测到 EOF 后优雅退出，Playwright 自动关闭浏览器
            if self._mcp_stdin:
                try:
                    self._mcp_stdin.close()
                except Exception:
                    pass
            try:
                await asyncio.wait_for(self._mcp_process.wait(), timeout=5)
            except (asyncio.TimeoutError, ProcessLookupError):
                try:
                    if sys.platform == 'win32':
                        self._mcp_process.terminate()
                    else:
                        pgid = os.getpgid(pid)
                        os.killpg(pgid, signal.SIGTERM)
                    await asyncio.wait_for(self._mcp_process.wait(), timeout=3)
                except (asyncio.TimeoutError, ProcessLookupError):
                    try:
                        if sys.platform == 'win32':
                            self._mcp_process.kill()
                            import subprocess as _sp
                            _sp.run(['taskkill', '/T', '/F', '/PID', str(pid)],
                                    capture_output=True, timeout=5)
                        else:
                            pgid = os.getpgid(pid)
                            os.killpg(pgid, signal.SIGKILL)
                    except Exception:
                        try:
                            self._mcp_process.kill()
                        except Exception:
                            logger.debug("Process kill via .kill() also failed, giving up")
            except Exception as exc:
                logger.warning(f"Failed to stop MCP subprocess cleanly: {exc}")
            self._mcp_process = None
            self._mcp_stdin = None
            self._mcp_stdout = None
            self._log_info(
                "MCP subprocess stopped"
                + (" (shared Chromium kept)" if not close_exec_chrome else " (browser closed)")
            )
        if close_exec_chrome:
            await self._stop_exec_chrome()

    async def _pipe_stderr(self):
        try:
            stderr = self._mcp_process.stderr
            if stderr is None:
                logger.debug("MCP stderr not available")
                return
            while True:
                line = await stderr.readline()
                if not line:
                    break
                text = line.decode(errors='replace').rstrip()
                if text:
                    logger.debug(f"[MCP] {text}")
        except Exception:
            logger.debug("MCP stderr pipe closed")

    async def _mcp_send(self, method: str, params: dict = None):
        self._mcp_req_id += 1
        req_id = self._mcp_req_id
        req = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params:
            req["params"] = params
        self._mcp_stdin.write((json.dumps(req) + "\n").encode())
        await self._mcp_stdin.drain()
        return req_id

    async def _mcp_notify(self, method: str):
        msg = {"jsonrpc": "2.0", "method": method}
        self._mcp_stdin.write((json.dumps(msg) + "\n").encode())
        await self._mcp_stdin.drain()

    async def _mcp_recv(self, timeout: float = 120) -> dict:
        while True:
            line = await asyncio.wait_for(self._mcp_stdout.readline(), timeout=timeout)
            if not line:
                code = self._mcp_process.returncode
                logger.error(f"MCP stdout closed (returncode={code})")
                return {}
            text = line.decode(errors='replace').strip()
            if not text:
                continue
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                logger.warning(f"MCP non-JSON stdout: {text[:200]}")
                continue

    async def _mcp_request(self, method: str, params: dict | None = None, *, timeout: float = 45) -> dict:
        """093：串行化 MCP 请求并按 JSON-RPC id 匹配响应，过滤通知/迟到响应。"""
        async with self._mcp_io_lock:
            req_id = await self._mcp_send(method, params or {})
            loop = asyncio.get_running_loop()
            deadline = loop.time() + timeout
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise asyncio.TimeoutError
                resp = await self._mcp_recv(timeout=remaining)
                if not resp:
                    return {}
                rid = resp.get("id")
                if rid is None:
                    # 服务端通知（如日志/进度）忽略
                    continue
                if rid != req_id:
                    logger.warning("MCP 响应 id 不匹配: 期望=%s 实际=%s", req_id, rid)
                    continue
                return resp

    async def _mcp_call_tool(
        self,
        action: str,
        selector: str,
        value: str,
        step_description: str = "",
        element_desc: str | None = None,
        timeout_ms: int = 30000,
        wait_mode: str | None = None,
        role: str | None = None,
        field_type: str | None = None,
    ) -> dict:
        if getattr(self, "_cancel_requested", False):
            return {"success": False, "error": "已停止（用户取消）"}
        from core.blank_click import execute_blank_click, should_use_blank_click
        from core.mcp_tabs import (
            list_tab_count,
            should_watch_for_new_tab,
            switch_to_new_tab_if_opened,
        )

        if should_use_blank_click(
            action=action,
            selector=selector,
            step_description=step_description,
        ):
            return await execute_blank_click(self._mcp_tools_call)

        # 控制信号优先于工具解析：LLM 主动报错时服务端（core/playwright_manager.py
        # 的同名分支）会保留原因文本；客户端此前落入 "Unknown action: error"，
        # 把 LLM 给出的失败原因整段丢掉，报告里只剩无意义的未知动作。
        action_key = (action or "").strip().lower()
        if action_key == "error":
            return {"success": False, "error": f"LLM error: {value}"}
        if action_key == "done":
            return {
                "success": False,
                "error": "LLM signaled done before executing an action",
            }

        mcp_tool = _resolve_mcp_tool(action)
        if not mcp_tool:
            return {"success": False, "error": f"Unknown action: {action}"}

        watch_tabs = should_watch_for_new_tab(action)
        count_before = 1
        if watch_tabs:
            try:
                count_before = await list_tab_count(self._mcp_tools_call)
            except Exception as exc:
                logger.warning("Pre-click tab list failed: %s", exc)

        args = self._build_mcp_args(
            action, selector, value, element_desc=element_desc, timeout_ms=timeout_ms,
            wait_mode=wait_mode, role=role, field_type=field_type,
        )
        # 上传路径 ASCII 安全化：MCP 对非 ASCII（中文）文件名静默失败（2026-10-16 实测）
        from core.upload_paths import cleanup_upload_temps, prepare_upload_args

        args, _up_temps = prepare_upload_args(args)
        # 025-ref-click: browser_wait_for 只扫主 frame——iframe 文本先跨 frame 即时检查
        if mcp_tool == "browser_wait_for" and (args.get("text") or "").strip():
            from core.mcp_args import verify_text_cross_frame
            hit = await verify_text_cross_frame(self._mcp_tools_call, args["text"])
            if hit:
                cleanup_upload_temps(_up_temps)
                logger.info("Cross-frame text hit at %s: %s", hit, args["text"][:40])
                return {"success": True, "error": None, "text": f"text visible in {hit}"}
        try:
            result = await self._mcp_tools_call(mcp_tool, args)
        finally:
            cleanup_upload_temps(_up_temps)
        if mcp_tool == "browser_wait_for" and not result.get("success") and (args.get("text") or "").strip():
            from core.mcp_args import verify_text_cross_frame
            hit = await verify_text_cross_frame(self._mcp_tools_call, args["text"])
            if hit:
                return {"success": True, "error": None, "text": f"text visible in {hit}"}

        if watch_tabs and result.get("success"):
            try:
                switched = await switch_to_new_tab_if_opened(
                    self._mcp_tools_call,
                    count_before=count_before,
                    result_text=result.get("text") or "",
                    settle_seconds=0.6,
                    retries=4,
                    retry_interval=0.5,
                )
                if switched:
                    self._log_info("Focused newly opened browser tab after click")
            except Exception as exc:
                logger.warning("New-tab switch after click failed: %s", exc)

        return result

    async def _mcp_tools_call(self, tool_name: str, arguments: dict) -> dict:
        """Call an MCP tool by exact name (e.g. browser_tabs)."""
        return await self._mcp_tools_call_once(tool_name, arguments, _retried=False)

    async def _apply_device_profile(self, profile) -> None:
        """076：客户端应用移动设备仿真。"""
        if not profile:
            return
        try:
            from core.device_emulation import _code, normalize_profile

            norm = normalize_profile(profile)
            if not norm:
                return
            w = norm.get("viewport_width")
            h = norm.get("viewport_height")
            if w and h:
                await self._mcp_tools_call("browser_resize", {"width": int(w), "height": int(h)})
            await self._mcp_tools_call("browser_run_code_unsafe", {"code": _code(norm)})
            self._log_info("设备仿真已应用")
        except Exception as exc:  # noqa: BLE001
            self._log_warning(f"应用设备仿真失败: {exc}")

    async def _apply_storage_state(self, state) -> None:
        """075：客户端执行前注入批次登录态。"""
        if not state:
            return
        try:
            from core.storage_state import _code

            res = await self._mcp_tools_call("browser_run_code_unsafe", {"code": _code(state)})
            if isinstance(res, dict) and res.get("success") is False:
                self._log_warning(f"注入登录态失败: {res.get('error')}")
            else:
                self._log_info("已注入批次登录态")
        except Exception as exc:  # noqa: BLE001
            self._log_warning(f"注入登录态异常: {exc}")

    async def _apply_network_profile(self, profile) -> None:
        """074：客户端执行前应用批次网络档位（幂等清理/重建）。"""
        try:
            from core.network_profile import normalize_profile
            norm = normalize_profile(profile)
        except Exception as exc:  # noqa: BLE001
            self._log_warning(f"network_profile 非法，忽略: {exc}")
            return
        applied = getattr(self, "_vt_network_applied", None)
        if not norm:
            if applied:
                try:
                    await self._mcp_tools_call("browser_unroute", {})
                    await self._mcp_tools_call(
                        "browser_network_state_set", {"state": "online"},
                    )
                except Exception:  # noqa: BLE001
                    pass
                self._vt_network_applied = None
            return
        try:
            await self._mcp_tools_call("browser_unroute", {})
            await self._mcp_tools_call(
                "browser_network_state_set",
                {"state": "offline" if norm.get("offline") else "online"},
            )
            if not norm.get("offline"):
                latency = int(norm.get("latency_ms") or 0)
                if latency:
                    code = (
                        "async (page) => {"
                        "  await page.route('**/*', async (route) => {"
                        f"    await new Promise((r) => setTimeout(r, {latency}));"
                        "    await route.continue();"
                        "  });"
                        "  return true;"
                        "}"
                    )
                    await self._mcp_tools_call(
                        "browser_run_code_unsafe", {"code": code},
                    )
                for route in norm.get("routes") or []:
                    args = {"pattern": route["pattern"], "status": route["status"]}
                    if route.get("body") is not None:
                        args["body"] = route["body"]
                    if route.get("content_type"):
                        args["contentType"] = route["content_type"]
                    if route.get("headers"):
                        args["headers"] = route["headers"]
                    await self._mcp_tools_call("browser_route", args)
            self._vt_network_applied = norm
            self._log_info(
                f"network profile applied: offline={bool(norm.get('offline'))} "
                f"latency={norm.get('latency_ms')} routes={len(norm.get('routes') or [])}"
            )
        except Exception as exc:  # noqa: BLE001 - 网络档位失败不阻断用例
            self._log_warning(f"应用网络档位失败: {exc}")

    async def _get_mcp_caps(self) -> list[str]:
        """032 US6：探测 MCP 工具表（缓存非空结果；失败静默返回空）。"""
        cached = getattr(self, "_mcp_caps_cache", None)
        if cached:
            return cached
        try:
            resp = await self._mcp_request("tools/list", {}, timeout=10)
            tools = ((resp or {}).get("result") or {}).get("tools") or []
            names = sorted(str(t.get("name")) for t in tools if isinstance(t, dict) and t.get("name"))
            if names:
                self._mcp_caps_cache = names
                self._log_info(f"MCP caps: {len(names)} tools (browser_find={'browser_find' in names})")
            return names
        except Exception as exc:  # noqa: BLE001
            logger.debug("MCP caps 探测失败: %s", exc)
            return []

    async def _mcp_tools_call_once(
        self, tool_name: str, arguments: dict, *, _retried: bool,
    ) -> dict:
        if not self._mcp_process_alive():
            return {
                "success": False,
                "error": "MCP stdout closed / process dead (browser closed by user?)",
            }
        if not self._mcp_stdin or not self._mcp_stdout:
            return {"success": False, "error": "MCP session pipes not ready"}
        try:
            # Keep timeout modest so a closed browser does not freeze the WS loop
            # 093：_mcp_request 串行化并按 JSON-RPC id 匹配响应，过滤通知/迟到响应
            resp = await self._mcp_request(
                "tools/call", {"name": tool_name, "arguments": arguments or {}}, timeout=45,
            )
            if not resp:
                await self._invalidate_mcp_session("MCP empty response / stdout closed")
                return {
                    "success": False,
                    "error": "MCP empty response (browser closed by user?)",
                }
            # Notifications / unrelated messages: require matching id when present
            result = resp.get("result")
            if result is None and resp.get("error"):
                err = resp.get("error")
                err_text = (
                    err.get("message") if isinstance(err, dict) else str(err)
                )
                if self._looks_like_dead_browser(str(err_text)):
                    await self._invalidate_mcp_session(str(err_text))
                return {"success": False, "error": str(err_text)}
            if not isinstance(result, dict):
                await self._invalidate_mcp_session("MCP malformed tools/call result")
                return {"success": False, "error": "MCP empty response"}
            is_error = result.get("isError", False)
            content = result.get("content", [])
            text = "".join(c.get("text", "") for c in content if isinstance(c, dict))
            out = {"success": not is_error, "text": text, "_content": content}
            if (not out["success"]) and self._looks_like_dead_browser(text):
                await self._invalidate_mcp_session(text[:160])
            return out
        except asyncio.TimeoutError:
            await self._invalidate_mcp_session("MCP tool call timed out")
            return {"success": False, "error": "MCP tool call timed out"}
        except Exception as exc:
            err = str(exc)
            await self._invalidate_mcp_session(f"MCP recv failed: {exc}")
            # Oversized snapshot line: recover MCP on live CDP and retry once
            if (
                not _retried
                and self._looks_like_mcp_protocol_glitch(err)
                and await self._recover_mcp_keeping_chrome(
                    f"MCP protocol glitch on {tool_name}: {err[:120]}"
                )
            ):
                return await self._mcp_tools_call_once(
                    tool_name, arguments, _retried=True,
                )
            return {"success": False, "error": f"MCP recv failed: {exc}"}

    async def _mcp_screenshot_base64(
        self, element_target: str | None = None, highlight: bool = False,
    ) -> Optional[str]:
        """Take a screenshot via MCP and return base64-encoded PNG.

        截图仅用于回传服务端落盘；客户端临时文件会尽量清理。
        032 US3：element_target 时先尽力高亮，再元素级截图；任何失败回退整页。
        """
        tmp_name = f"_fail_{int(time.time() * 1000)}.png"
        tmp_paths: list[Path] = []
        try:
            result: dict
            if element_target:
                try:
                    if highlight:
                        try:
                            await self._mcp_call_tool("highlight", element_target, "")
                        except Exception:
                            pass
                    result = await self._mcp_call_tool("screenshot", element_target, tmp_name)
                    _content = result.get("_content") or []
                    if not result.get("success") and not self._extract_screenshot_base64(_content):
                        raise RuntimeError(
                            result.get("error") or result.get("text") or "element screenshot failed"
                        )
                    if highlight:
                        try:
                            await self._mcp_call_tool("hide_highlight", "", "")
                        except Exception:
                            pass
                except Exception as exc:
                    logger.warning(
                        "Element screenshot failed, fallback to full page: %s", exc,
                    )
                    result = await self._mcp_call_tool("screenshot", "", tmp_name)
            else:
                result = await self._mcp_call_tool("screenshot", "", tmp_name)
            content = result.get("_content", []) or []
            # 记录 MCP 可能落盘的路径，便于回传后清理
            for c in content:
                if not isinstance(c, dict) or c.get("type") != "text":
                    continue
                text = c.get("text", "")
                for prefix in ("Screenshot saved to:", "Saved to:"):
                    if prefix in text:
                        path = text.split(prefix)[-1].strip().split("\n")[0].strip()
                        if path:
                            tmp_paths.append(Path(path))
                m = re.search(r'\[Screenshot of full page\]\(([^)]+)\)', text)
                if m:
                    tmp_paths.append(Path(m.group(1)))
            # 也尝试 cwd 下的临时文件名
            tmp_paths.append(Path(tmp_name))

            b64 = self._extract_screenshot_base64(content)
            if b64:
                return b64
            if not result.get("success"):
                logger.warning(
                    "MCP screenshot failed without image payload: %s",
                    (result.get("error") or result.get("text") or "")[:120],
                )
            return None
        except Exception as exc:
            logger.warning(f"MCP screenshot failed: {exc}")
            return None
        finally:
            for p in tmp_paths:
                try:
                    if p.exists() and p.is_file():
                        p.unlink()
                except OSError:
                    pass

    @staticmethod
    def _extract_screenshot_base64(content: list) -> Optional[str]:
        for c in content:
            if not isinstance(c, dict):
                continue
            t = c.get("type")
            if t == "image":
                data = c.get("data", "")
                if data and len(data) > 100:
                    return data
            if t == "resource":
                res = c.get("resource", {})
                for key in ("blob", "text"):
                    data = res.get(key)
                    if data:
                        return data if isinstance(data, str) and len(data) > 100 else None
            if t == "text":
                text = c.get("text", "")
                # 格式1: "Screenshot saved to: <path>"
                for prefix in ("Screenshot saved to:", "Saved to:"):
                    if prefix in text:
                        path = text.split(prefix)[-1].strip().split("\n")[0].strip()
                        p = Path(path)
                        if p.exists():
                            return base64.b64encode(p.read_bytes()).decode("utf-8")
                # 格式2: "- [Screenshot of full page](<path>)"
                m = re.search(r'\[Screenshot of full page\]\(([^)]+)\)', text)
                if m:
                    p = Path(m.group(1))
                    if p.exists():
                        return base64.b64encode(p.read_bytes()).decode("utf-8")
        return None

    @staticmethod
    def _build_mcp_args(
        action: str,
        selector: str,
        value: str,
        element_desc: str | None = None,
        timeout_ms: int = 30000,
        wait_mode: str | None = None,
        role: str | None = None,
        field_type: str | None = None,
    ) -> dict:
        from core.mcp_args import build_mcp_args
        return build_mcp_args(
            action, selector=selector, element_desc=element_desc,
            value=value, timeout_ms=timeout_ms, wait_mode=wait_mode,
            role=role, field_type=field_type,
        )

    # ---- messaging ----

    async def _send(self, msg_type: WSMessageType, run_id: str = None, payload: dict = None):
        if not self._ws:
            return
        msg = WSMessage(
            type=msg_type,
            agent_id=self.agent_id or "",
            run_id=run_id,
            payload=payload or {},
        )
        await self._ws.send(msg.model_dump_json())

    @staticmethod
    def _agent_version() -> str:
        try:
            from agent.updater import _read_version_file

            return _read_version_file()
        except Exception:  # noqa: BLE001
            return ""

    def _agent_resources(self) -> dict:
        """075：上报 CPU/内存/平台/实例数，供节点视图与调度展示。"""
        info = {
            "platform": platform.system() + " " + platform.release(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count() or 0,
            "instance_index": self._instance_index,
            "instance_count": self._instance_count,
        }
        try:
            if hasattr(os, "getloadavg"):
                info["loadavg"] = [round(x, 2) for x in os.getloadavg()]
        except Exception:  # noqa: BLE001
            pass
        try:
            mem_total = mem_available = 0
            with open("/proc/meminfo", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        mem_total = int(line.split()[1]) // 1024
                    elif line.startswith("MemAvailable:"):
                        mem_available = int(line.split()[1]) // 1024
            info["memory_total_mb"] = mem_total
            info["memory_available_mb"] = mem_available
        except Exception:  # noqa: BLE001
            pass
        return info

    async def _send_registration(self):
        # 能力标识 ↔ WS 消息类型（029 契约 §4）：声明 CAP_API_TEST 才会收到
        # api_request 并被等待 api_response。历史教训：compiled_script 曾在客户端
        # 漏声明，服务端按超时空等——新增能力必须两端同步修改。
        caps = [
            "mcp", "playwright", "ui_testing", "local_browser",
            "compiled_script", CAP_API_TEST,
        ]
        reg = AgentRegistration(
            name=self.agent_name,
            hostname=self.hostname,
            ip_address=self.ip_address,
            capabilities=caps,
            version=self._agent_version(),
            node_name=self._node_name,
            instance_index=self._instance_index,
            instance_count=self._instance_count,
            labels=self._labels,
            resources=self._agent_resources(),
        )
        await self._send(WSMessageType.REGISTERED, payload=reg.model_dump())

    async def send_result(self, run_id: str, result: dict) -> None:
        """发送 observe/act 执行结果回 Server。"""
        await self._send(WSMessageType.STEP_RESULT, run_id, result)

    async def _send_heartbeat(self):
        await self._send(WSMessageType.HEARTBEAT)

    # ---- message handler ----

    async def _handle_message(self, raw: dict):
        try:
            msg = WSMessage(**raw)
            logger.debug(f"Received message type={msg.type} run_id={msg.run_id}")
        except Exception:
            logger.warning(f"Invalid message: {raw}")
            return

        if msg.type == WSMessageType.RUN_START:
            payload = msg.payload or {}
            backend = (payload.get("backend") or "playwright_mcp").strip()
            shared_cdp = backend == "hybrid"
            reuse_existing = bool(payload.get("reuse_existing_browser"))
            navigate = payload.get("navigate_base_url", True)
            if reuse_existing:
                self._log_info(
                    f"Run {msg.run_id} — reuse existing browser "
                    f"backend={backend} shared_cdp={shared_cdp}"
                )
            else:
                self._log_info(
                    f"Run {msg.run_id} started — launching browser "
                    f"backend={backend} shared_cdp={shared_cdp}"
                )
            self._active_run_id = msg.run_id
            _bid = payload.get("batch_id")
            if _bid:
                try:
                    self._active_batch_id = int(_bid)
                except (TypeError, ValueError):
                    self._active_batch_id = None
            else:
                self._active_batch_id = None
            self._active_backend = backend
            self._cancel_requested = False
            self._emit_status('busy')
            ready_ok = False
            ready_err = ""
            try:
                await self._ensure_mcp_session(
                    shared_cdp=shared_cdp, reuse_existing=reuse_existing
                )

                # BASE URL 由 Playwright MCP 直接导航，不经 LLM（批量后续用例可跳过）
                base_url = (payload.get("base_url") or "").strip()
                if navigate and base_url:
                    self._log_info(f"Playwright navigating to BASE URL: {base_url}")
                    nav = await self._mcp_call_tool("goto", "", base_url)
                    if not nav.get("success"):
                        err_text = str(nav.get("error") or nav.get("text") or "unknown")
                        # 浏览器被手动关闭时，snapshot 偶发仍“成功”，goto 才暴露 ECONNREFUSED
                        if shared_cdp and (
                            self._looks_like_dead_browser(err_text)
                            or not await self._is_exec_cdp_alive()
                        ):
                            await self._restart_mcp_for_dead_browser(
                                shared_cdp=True,
                                why="BASE URL navigation hit dead CDP/browser",
                            )
                            nav = await self._mcp_call_tool("goto", "", base_url)
                            err_text = str(nav.get("error") or nav.get("text") or "unknown")
                        elif (not shared_cdp) and self._looks_like_dead_browser(err_text):
                            await self._restart_mcp_for_dead_browser(
                                shared_cdp=False,
                                why="BASE URL navigation hit dead browser",
                            )
                            nav = await self._mcp_call_tool("goto", "", base_url)
                            err_text = str(nav.get("error") or nav.get("text") or "unknown")
                        if not nav.get("success"):
                            ready_err = f"导航失败，已停止执行: {base_url} — {err_text}"
                            self._log_warning(ready_err)
                        else:
                            ready_ok = True
                    else:
                        ready_ok = True
                elif not navigate:
                    self._log_info("Skip BASE URL navigation (batch follow-up, keep session)")
                    ready_ok = True
                else:
                    ready_ok = True
            except Exception as e:
                ready_err = str(e)
                self._log_error(f"Failed to start MCP for run {msg.run_id}: {e}")
                self._emit_status('error')
                self._active_run_id = None
                self._active_backend = None
                await self._send(
                    WSMessageType.ERROR, msg.run_id,
                    {"message": f"MCP start failed: {e}", "ready": False},
                )
            else:
                # Single ACK so server.request(RUN_START) unblocks exactly once
                await self._send(
                    WSMessageType.SNAPSHOT_RESULT,
                    msg.run_id,
                    {
                        "text": (
                            "(browser ready)" if ready_ok
                            else f"(browser not ready: {ready_err})"
                        ),
                        "ready": ready_ok,
                        "error": ready_err or None,
                    },
                )
                if not ready_ok:
                    self._emit_status('error')
                    self._active_run_id = None
                    self._active_backend = None
                    self._log_warning(
                        f"Browser not ready for run {msg.run_id}: {ready_err or 'unknown'}"
                    )
                else:
                    # 074：导航完成后应用批次网络档位（离线/延迟/Mock）
                    await self._apply_network_profile(payload.get("network_profile"))
                    # 075：注入批次登录态（cookies/localStorage）
                    await self._apply_storage_state(payload.get("storage_state"))
                    # 076：应用移动设备仿真
                    await self._apply_device_profile(payload.get("device_profile"))

        elif msg.type == WSMessageType.RUN_END:
            self._log_info(f"Run {msg.run_id} ended — keep browser session for next case")
            try:
                if self._mcp_process:
                    await self._mcp_call_tool("snapshot", "", "")
            except Exception as e:
                self._log_warning(f"Error during run end: {e}")
            self._active_run_id = None
            self._active_step_order = None
            self._active_backend = None
            self._active_batch_id = None
            self._emit_status('idle')

        elif msg.type == WSMessageType.GET_SNAPSHOT:
            await self._handle_get_snapshot(msg.run_id)

        elif msg.type == WSMessageType.GET_SCREENSHOT:
            await self._handle_get_screenshot(msg.run_id)

        elif msg.type == WSMessageType.LIVE_INPUT:
            await self._handle_live_input(msg.run_id, msg.payload or {})

        elif msg.type == WSMessageType.STEP_EXECUTE:
            p = msg.payload or {}
            tc = p.get("tool_call") if isinstance(p.get("tool_call"), dict) else {}
            action = (tc.get("action") or p.get("action") or "").strip()
            if action == "observe":
                await self._handle_observe(msg)
            elif "tool_call" in p and "step_order" in p:
                # 逐步执行路径：含 tool_call + step_order
                await self._handle_step_execute(msg)
            else:
                # AgentBridge act：action/selector/value 在 payload 顶层
                await self._handle_act(msg)

        elif msg.type == WSMessageType.RUN_COMPILED_SCRIPT:
            # 回放不带 RUN_START：显式绑定本次 run 上下文，结束后清空，
            # 否则 RUN_LOG 前缀会沿用上一个 run 的 id（服务端巡检日志会误导）
            _prev_active_run = self._active_run_id
            self._active_run_id = msg.run_id or self._active_run_id
            self._active_backend = "compiled_script"
            try:
                await self._handle_run_compiled_script(msg)
            finally:
                self._active_run_id = None
                self._active_backend = None

        elif msg.type == WSMessageType.API_REQUEST:
            # 029 接口测试：无 RUN_START/浏览器上下文，独立执行一条 HTTP 请求，
            # 用同一 run_id 回 api_response。
            await self._handle_api_request(msg)

        elif msg.type == WSMessageType.SHUTDOWN:
            self._log_info("Shutdown signal received — closing browser")
            try:
                await self._stop_mcp()
            except Exception as e:
                self._log_error(f"Error shutting down MCP: {e}")

        elif msg.type == WSMessageType.CANCEL_RUN:
            self._log_info(f"Cancel run signal received for {msg.run_id}")
            self._cancel_requested = True
            # Best-effort: abort in-flight act; keep browser for subsequent cases
            try:
                if self._active_run_id and (
                    not msg.run_id or msg.run_id == self._active_run_id
                ):
                    await self._send(
                        WSMessageType.RUN_COMPLETE,
                        msg.run_id or self._active_run_id,
                        {
                            "status": "cancelled",
                            "error": "用户停止执行",
                            "steps": [],
                        },
                    )
                    self._active_run_id = None
                    self._emit_status("idle")
            except Exception as e:
                self._log_warning(f"Cancel run cleanup: {e}")

        elif msg.type == WSMessageType.HEARTBEAT:
            pass

        elif msg.type == WSMessageType.RECORDING_START:
            await self._handle_recording_start(msg)

        elif msg.type == WSMessageType.RECORDING_STOP:
            await self._handle_recording_stop(msg)

    async def _handle_run_compiled_script(self, msg: WSMessage):
        """Run a solidified whole-case Playwright Python script.

        - Dry-run (forced headless): ephemeral Chromium, always closed after.
        - User / batch runs: shared hybrid CDP Chromium. When ``keep_browser``
          (multi-case batch / follow-up), do not close Chrome so login survives.
        """
        import tempfile
        import time as _time
        from pathlib import Path

        payload = msg.payload or {}
        script = payload.get("script") or ""
        base_url = (payload.get("base_url") or "").strip()
        case_id = payload.get("case_id") or 0
        keep_browser = bool(payload.get("keep_browser"))
        # 037：验证码断点尾段——浏览器已停在登录后页面，跳过起始导航
        skip_initial_goto = bool(payload.get("skip_initial_goto"))
        t0 = _time.monotonic()
        # 032 US2：console 错误证据（回放窗口内采集；随结果回传）
        _console_errors: list[str] = []
        if not script.strip():
            await self._send(
                WSMessageType.COMPILED_SCRIPT_RESULT,
                msg.run_id,
                {"success": False, "error": "empty compiled_script", "duration_ms": 0},
            )
            return

        self._log_info(
            f"Running compiled Playwright script for case={case_id} "
            f"keep_browser={keep_browser}"
        )
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=f"vt_case_{case_id}_", suffix=".py")
            os.close(fd)
            Path(tmp_path).write_text(script, encoding="utf-8")

            from playwright.async_api import expect as _playwright_expect
            ns: dict = {
                "__name__": "__vt_compiled__",
                "expect": _playwright_expect,
            }
            code = compile(script, tmp_path, "exec")
            import os as _os
            import json as _json
            _prev_env = _os.environ.get("VT_SCRIPT_PARAMS")
            _os.environ["VT_SCRIPT_PARAMS"] = _json.dumps(payload.get("params") or {})
            try:
                exec(code, ns, ns)
            finally:
                if _prev_env is None:
                    _os.environ.pop("VT_SCRIPT_PARAMS", None)
                else:
                    _os.environ["VT_SCRIPT_PARAMS"] = _prev_env
            fn = ns.get(f"test_case_{int(case_id)}")
            if not callable(fn):
                for k, v in ns.items():
                    if k.startswith("test_case_") and callable(v):
                        fn = v
                        break
            if not callable(fn):
                raise RuntimeError("compiled script has no test_case_* entrypoint")

            from playwright.async_api import async_playwright

            if "headless" in payload:
                headless = bool(payload.get("headless"))
            else:
                headless = bool(self._headless)

            # Forced headless = dry-run verify: never touch shared session.
            ephemeral = ("headless" in payload and headless) and not keep_browser

            async with async_playwright() as p:
                browser = None
                owned_launch = False
                if ephemeral:
                    launch_kwargs: dict = {"headless": True}
                    chrome_exe = self._resolve_chrome_exe()
                    if chrome_exe and os.path.isfile(chrome_exe):
                        launch_kwargs["executable_path"] = chrome_exe
                        self._log_info(
                            f"compiled_script dry-run Chromium: {chrome_exe}"
                        )
                    browser = await p.chromium.launch(**launch_kwargs)
                    owned_launch = True
                    context = await browser.new_context()
                    page = await context.new_page()
                else:
                    # Detach MCP first so Playwright can own the CDP session briefly.
                    try:
                        await self._stop_mcp(close_exec_chrome=False)
                    except Exception:
                        pass
                    if not await self._is_exec_cdp_alive():
                        await self._start_exec_chrome_cdp()
                    cdp = self._exec_cdp_http
                    if not cdp:
                        raise RuntimeError("shared CDP Chromium not available")
                    self._log_info(
                        f"compiled_script connect_over_cdp {cdp} "
                        f"headless={headless} keep_browser={keep_browser}"
                    )
                    browser = await p.chromium.connect_over_cdp(cdp)
                    if browser.contexts:
                        context = browser.contexts[0]
                    else:
                        ctx_kwargs: dict = {}
                        if not headless:
                            ctx_kwargs["no_viewport"] = True
                        context = await browser.new_context(**ctx_kwargs)
                    page = context.pages[0] if context.pages else await context.new_page()

                # 032 US2：console 错误证据（console error + 未捕获异常；随结果回传）
                try:
                    def _vt_on_console(_m, _bucket=_console_errors):
                        try:
                            if (_m.type or "") == "error":
                                _t = (_m.text or "").strip()
                                if _t:
                                    _bucket.append(f"[error] {_t[:300]}")
                        except Exception:
                            pass

                    def _vt_on_pageerror(_e, _bucket=_console_errors):
                        try:
                            _bucket.append(f"[pageerror] {str(_e)[:300]}")
                        except Exception:
                            pass

                    page.on("console", _vt_on_console)
                    page.on("pageerror", _vt_on_pageerror)
                except Exception:
                    pass

                script_nav = bool(
                    re.search(r"page\s*\.\s*goto\s*\(", script or "", re.I)
                )
                # Global action/nav timeouts (Playwright equivalent of implicit wait).
                try:
                    from core.script_templates import (
                        DEFAULT_ACTION_TIMEOUT_MS,
                        DEFAULT_NAVIGATION_TIMEOUT_MS,
                    )
                    page.set_default_timeout(DEFAULT_ACTION_TIMEOUT_MS)
                    page.set_default_navigation_timeout(DEFAULT_NAVIGATION_TIMEOUT_MS)
                except Exception:
                    page.set_default_timeout(30_000)
                    page.set_default_navigation_timeout(60_000)
                if base_url and not script_nav and not skip_initial_goto:
                    await page.goto(
                        base_url, wait_until="domcontentloaded", timeout=60000
                    )
                    await page.wait_for_timeout(800)

                enhance = payload.get("enhance") or {}
                if not isinstance(enhance, dict):
                    enhance = {}
                try:
                    from core.runtime_enhance import (
                        install_native_dialog_handler,
                        run_with_settle_retry,
                        tracing_on_failure,
                    )
                except Exception as enh_imp_exc:
                    self._log_info(
                        f"runtime_enhance unavailable: {enh_imp_exc}"
                    )
                    install_native_dialog_handler = None  # type: ignore
                    run_with_settle_retry = None  # type: ignore
                    tracing_on_failure = None  # type: ignore

                if install_native_dialog_handler and enhance.get(
                    "native_dialog", True
                ):
                    install_native_dialog_handler(
                        page,
                        policy=str(enhance.get("dialog_policy") or "accept"),
                    )

                traces_dir = os.path.join(
                    getattr(self, "_report_dir", None) or "reports",
                    "traces",
                )

                _script_params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
                _accepts_params = False
                try:
                    import inspect as _inspect
                    _sig = _inspect.signature(fn)
                    _accepts_params = "params" in _sig.parameters or len(_sig.parameters) >= 2
                except (TypeError, ValueError):
                    _accepts_params = False

                async def _once():
                    if _accepts_params:
                        await fn(page, _script_params)
                    else:
                        await fn(page)

                async def _run_enhanced():
                    retries = int(enhance.get("settle_retry", 1) or 0)
                    settle_ms = int(enhance.get("settle_ms", 800) or 800)
                    if run_with_settle_retry:
                        await run_with_settle_retry(
                            _once,
                            page=page,
                            retries=retries,
                            settle_ms=settle_ms,
                        )
                    else:
                        await _once()

                tr = None
                try:
                    if tracing_on_failure and enhance.get("trace_on_fail", True):
                        async with tracing_on_failure(
                            context,
                            out_dir=traces_dir,
                            case_id=int(case_id or 0),
                            enabled=True,
                        ) as tr:
                            await _run_enhanced()
                    else:
                        await _run_enhanced()
                    self._last_compiled_trace_path = None
                except Exception:
                    self._last_compiled_trace_path = (
                        getattr(tr, "trace_path", None) if tr is not None else None
                    )
                    raise

                if owned_launch:
                    await browser.close()
                elif not keep_browser:
                    # Single-case run: close shared Chromium (SHUTDOWN may also fire).
                    try:
                        await browser.close()
                    except Exception:
                        pass
                    await self._stop_exec_chrome()
                else:
                    # Disconnect Playwright client only — leave Chromium for next case.
                    # connect_over_cdp: avoid browser.close() (that would kill Chrome).
                    self._log_info(
                        "compiled_script done — shared Chromium kept for next case"
                    )

            await self._send(
                WSMessageType.COMPILED_SCRIPT_RESULT,
                msg.run_id,
                {
                    "success": True,
                    "error": None,
                    "duration_ms": int((_time.monotonic() - t0) * 1000),
                    "console_errors": _console_errors[:50],
                },
            )
        except Exception as exc:
            err_s = str(exc)
            err_s = translate_compiled_script_error(err_s)
            if "Executable doesn't exist" in err_s or "playwright install" in err_s.lower():
                self._log_info(f"compiled_script dry-run infra fail: {err_s[:180]}")
            else:
                self._log_error(f"compiled_script failed: {err_s[:300]}")
            await self._send(
                WSMessageType.COMPILED_SCRIPT_RESULT,
                msg.run_id,
                {
                    "success": False,
                    "error": err_s,
                    "duration_ms": int((_time.monotonic() - t0) * 1000),
                    "trace_path": getattr(self, "_last_compiled_trace_path", None),
                    "console_errors": _console_errors[:50],
                },
            )
        finally:
            self._last_compiled_trace_path = None
            # 093：编译脚本失败时也释放本次启动的浏览器/共享 Chromium（原实现失败路径不清理）
            try:
                _b = locals().get("browser")
                _owned = bool(locals().get("owned_launch", False))
                if _b is not None and (_owned or not keep_browser):
                    with contextlib.suppress(Exception):
                        await _b.close()
            except Exception:  # noqa: BLE001
                logger.debug("compiled cleanup browser close failed", exc_info=True)
            if not keep_browser:
                with contextlib.suppress(Exception):
                    await self._stop_exec_chrome()
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    async def _handle_api_request(self, msg: WSMessage):
        """执行服务端派发的单个 HTTP 请求并回传 api_response（契约 §4）。

        body 五类型语义对齐 request_builder._build_body；响应体超过 1MB 截断并置
        truncated=true；任何异常都转成 ``{"success": False, "error": ...}`` 回传，
        绝不冒泡断连。
        """
        run_id = msg.run_id
        started = time.perf_counter()
        try:
            req = ApiRequestPayload(**(msg.payload or {}))
        except Exception as exc:
            await self._send(
                WSMessageType.API_RESPONSE,
                run_id,
                _api_error_payload(started, f"api_request payload 非法: {exc}"),
            )
            return

        headers = dict(req.headers or {})
        if req.body.get("type") == "json" and not any(
            key.lower() == "content-type" for key in headers
        ):
            headers["Content-Type"] = _JSON_CONTENT_TYPE
        self._log_info(
            f"API 请求 {req.method} {req.url} timeout_ms={req.timeout_ms} "
            f"follow_redirects={req.follow_redirects} verify_ssl={req.verify_ssl} "
            f"headers={_mask_api_headers(headers)}"
        )
        try:
            client = _create_api_http_client(
                verify_ssl=req.verify_ssl,
                follow_redirects=req.follow_redirects,
            )
            try:
                resp = await client.request(
                    method=req.method,
                    url=req.url,
                    headers=headers or None,
                    timeout=_api_timeout_seconds(req.timeout_ms),
                    **_api_body_kwargs(req.body),
                )
            finally:
                await client.aclose()
            result = _api_response_payload(resp, started)
        except Exception as exc:
            result = _api_error_payload(started, _api_error_label(exc))

        error = result.get("error")
        self._log_info(
            f"API 响应 run_id={run_id} success={result.get('success')} "
            f"status={result.get('status')} duration_ms={result.get('duration_ms')} "
            f"size={result.get('size')} truncated={result.get('truncated')}"
            + (f" error={error}" if error else "")
        )
        await self._send(WSMessageType.API_RESPONSE, run_id, result)

    # ── 077：客户端界面接管 ────────────────────────────────────────────

    @property
    def active_batch_id(self) -> Optional[int]:
        return self._active_batch_id

    @property
    def has_active_run(self) -> bool:
        return bool(self._active_run_id)

    async def live_screenshot_b64(self) -> str:
        """客户端界面接管：获取当前页面截图（base64 PNG）。"""
        if not self._mcp_process_alive():
            try:
                await self._ensure_mcp_session(shared_cdp=self._exec_cdp_http is not None)
            except Exception as exc:  # noqa: BLE001
                self._log_warning(f"接管截图启动浏览器失败: {exc}")
                return ""
        return await self._mcp_screenshot_base64() or ""

    async def live_click(self, x: float, y: float) -> bool:
        code = f"async (page) => {{ await page.mouse.click({float(x)}, {float(y)}); return true; }}"
        res = await self._mcp_tools_call("browser_run_code_unsafe", {"code": code})
        return bool(isinstance(res, dict) and res.get("success"))

    async def live_type(self, text: str) -> bool:
        import json as _json

        code = f"async (page) => {{ await page.keyboard.type({_json.dumps(text)}); return true; }}"
        res = await self._mcp_tools_call("browser_run_code_unsafe", {"code": code})
        return bool(isinstance(res, dict) and res.get("success"))

    async def live_press(self, key: str) -> bool:
        import json as _json

        code = f"async (page) => {{ await page.keyboard.press({_json.dumps(key)}); return true; }}"
        res = await self._mcp_tools_call("browser_run_code_unsafe", {"code": code})
        return bool(isinstance(res, dict) and res.get("success"))

    async def request_batch_control(self, action: str) -> bool:
        """客户端界面暂停/停止当前批次（服务端落 control_store）。"""
        if action not in ("pause", "resume", "stop"):
            return False
        run_id = f"ctl-{uuid.uuid4().hex[:10]}"
        await self._send(
            WSMessageType.CLIENT_CONTROL, run_id,
            {"action": action, "batch_id": self._active_batch_id},
        )
        return True

    async def _handle_live_input(self, run_id: str, payload: dict) -> None:
        """074：人工接管——点击坐标 / 输入文本 / 按键，直接驱动当前页面。"""
        import json as _json
        action = str(payload.get("action") or "").strip()
        try:
            code = None
            if action == "click_xy":
                x = float(payload.get("x") or 0)
                y = float(payload.get("y") or 0)
                code = (
                    "async (page) => { await page.mouse.click("
                    f"{x}, {y}); return true; }}"
                )
            elif action == "type_text":
                text = str(payload.get("text") or "")
                code = (
                    "async (page) => { await page.keyboard.type("
                    f"{_json.dumps(text)}); return true; }}"
                )
            elif action == "press_key":
                key = str(payload.get("key") or "")
                code = (
                    "async (page) => { await page.keyboard.press("
                    f"{_json.dumps(key)}); return true; }}"
                )
            else:
                await self._send(
                    WSMessageType.LIVE_INPUT_RESULT, run_id,
                    {"success": False, "error": f"unknown action: {action}"},
                )
                return
            res = await self._mcp_tools_call("browser_run_code_unsafe", {"code": code})
            ok = bool(isinstance(res, dict) and res.get("success"))
            await self._send(
                WSMessageType.LIVE_INPUT_RESULT, run_id,
                {"success": bool(ok), "error": None if ok else str(res)[:300]},
            )
        except Exception as e:  # noqa: BLE001
            await self._send(
                WSMessageType.LIVE_INPUT_RESULT, run_id,
                {"success": False, "error": str(e)[:300]},
            )

    async def _handle_get_screenshot(self, run_id: str):
        try:
            # 074：实时查看可能在空闲时调用，需先冷启动/恢复浏览器会话
            if not self._mcp_process_alive():
                if self._active_run_id and self._active_run_id != run_id:
                    self._active_run_id = None
                    self._active_step_order = None
                    self._active_backend = None
                try:
                    shared = self._exec_cdp_http is not None
                    await self._ensure_mcp_session(shared_cdp=shared)
                except Exception as exc:  # noqa: BLE001
                    self._log_warning(f"Live screenshot: failed to start browser: {exc}")
            ss_b64 = await self._mcp_screenshot_base64()
            await self._send(
                WSMessageType.SCREENSHOT_RESULT, run_id,
                {"screenshot_base64": ss_b64 or ""},
            )
        except Exception as e:
            await self._send(WSMessageType.ERROR, run_id, {"message": str(e)})

    async def _handle_get_snapshot(self, run_id: str):
        try:
            text = "(page not available)"
            if not self._mcp_process_alive():
                active = self._active_run_id
                same_run = bool(active) and run_id == active
                if same_run:
                    recovered = await self._recover_mcp_keeping_chrome(
                        "Snapshot: MCP dead mid-run"
                    )
                    if not recovered:
                        text = self.BROWSER_CLOSED_SNAPSHOT_MARK
                        await self._abort_run_for_closed_browser(
                            "Snapshot: MCP/browser dead mid-run"
                        )
                else:
                    # 不是当前 run（例如上一次执行/探索的 active run 残留、浏览器已死）：
                    # 清理残留状态并恢复会话，否则新的 browse/执行永远开不起浏览器。
                    if active and active != run_id:
                        self._log_warning(
                            f"Snapshot: stale active run {active} with dead MCP — "
                            f"clearing and recovering for {run_id}"
                        )
                        self._active_run_id = None
                        self._active_step_order = None
                        self._active_backend = None
                        self._emit_status('idle')
                    # Idle between runs — recover so the next case can start
                    try:
                        shared = self._exec_cdp_http is not None
                        await self._ensure_mcp_session(shared_cdp=shared)
                    except Exception as exc:
                        self._log_warning(f"Snapshot: failed to recover browser: {exc}")
            if self._mcp_process_alive() and text != self.BROWSER_CLOSED_SNAPSHOT_MARK:
                try:
                    result = await asyncio.wait_for(
                        self._mcp_call_tool("snapshot", "", ""), timeout=15
                    )
                    text = result.get("text") or result.get("error") or "(empty page)"
                    if (
                        not result.get("success")
                        and self._looks_like_mcp_protocol_glitch(str(text))
                    ):
                        if await self._recover_mcp_keeping_chrome(
                            "Snapshot MCP protocol glitch"
                        ):
                            result = await asyncio.wait_for(
                                self._mcp_call_tool("snapshot", "", ""), timeout=15
                            )
                            text = result.get("text") or result.get("error") or "(empty page)"
                    if (
                        not result.get("success")
                        and self._looks_like_dead_browser(str(text))
                    ):
                        if self._run_in_progress():
                            recovered = await self._recover_mcp_keeping_chrome(
                                "Snapshot hit dead MCP mid-run"
                            )
                            if recovered:
                                result = await asyncio.wait_for(
                                    self._mcp_call_tool("snapshot", "", ""), timeout=15
                                )
                                text = (
                                    result.get("text")
                                    or result.get("error")
                                    or "(empty page)"
                                )
                            else:
                                await self._abort_run_for_closed_browser(
                                    "Snapshot hit dead browser mid-run"
                                )
                                text = self.BROWSER_CLOSED_SNAPSHOT_MARK
                        else:
                            shared = self._exec_cdp_http is not None
                            await self._restart_mcp_for_dead_browser(
                                shared_cdp=shared,
                                why="snapshot hit dead browser",
                            )
                            result = await asyncio.wait_for(
                                self._mcp_call_tool("snapshot", "", ""), timeout=15
                            )
                            text = result.get("text") or result.get("error") or "(empty page)"
                    if (
                        text != self.BROWSER_CLOSED_SNAPSHOT_MARK
                        and len(text) > self.SNAPSHOT_TEXT_LIMIT
                    ):
                        from core.snapshot_compress import compress_snapshot
                        text = compress_snapshot(text, max_chars=self.SNAPSHOT_TEXT_LIMIT)
                except asyncio.TimeoutError:
                    text = "(snapshot timeout)"
                    await self._invalidate_mcp_session("snapshot timeout")
                except Exception as exc:
                    if self._looks_like_mcp_protocol_glitch(str(exc)):
                        if await self._recover_mcp_keeping_chrome(
                            f"Snapshot recv glitch: {exc}"
                        ):
                            try:
                                result = await asyncio.wait_for(
                                    self._mcp_call_tool("snapshot", "", ""), timeout=15
                                )
                                text = (
                                    result.get("text")
                                    or result.get("error")
                                    or "(empty page)"
                                )
                            except Exception:
                                text = "(snapshot unavailable)"
                        else:
                            text = "(snapshot unavailable)"
                    else:
                        text = "(snapshot unavailable)"
            await self._send(
                WSMessageType.SNAPSHOT_RESULT, run_id,
                SnapshotPayload(text=text).model_dump(),
            )
        except Exception as e:
            await self._send(WSMessageType.ERROR, run_id, {"message": str(e)})

    async def _handle_step_execute(self, msg: WSMessage):
        tc = msg.payload.get("tool_call", {})
        step_order = msg.payload.get("step_order", 1)
        desc = msg.payload.get("description", "")
        t_start = time.monotonic()

        action = tc.get("action", "")
        selector = tc.get("selector") or ""
        value = tc.get("value")
        role = tc.get("role")
        field_type = tc.get("field_type")

        result = StepResultPayload(
            step_order=step_order,
            success=False,
            thinking=f"Executing: {action}",
            action=f"{action}({selector})",
        )

        try:
            if not self._mcp_process_alive():
                # Protocol glitch / MCP crash with Chrome still up → recover, don't abort
                recovered = await self._recover_mcp_keeping_chrome(
                    f"Step {step_order}: MCP dead"
                )
                if not recovered:
                    result.error = await self._abort_run_for_closed_browser(
                        f"Step {step_order}: MCP/browser dead"
                    )
                    result.thinking = result.error
                    result.success = False
                    result.duration_ms = (time.monotonic() - t_start) * 1000
                    await self._send(
                        WSMessageType.STEP_RESULT, msg.run_id, result.model_dump(),
                    )
                    return

            if action == "error":
                result.thinking = value or "LLM reported error for this step"
                result.action = f"error({value})"
                result.success = False
                result.error = value or "LLM reported error"
                result.screenshot_base64 = await self._mcp_screenshot_base64()

            elif action == "done":
                result.thinking = value or "LLM marked step done"
                result.action = f"done({value})"
                result.success = True
                result.screenshot_base64 = await self._mcp_screenshot_base64()

            else:
                mcp_result = await self._mcp_call_tool(
                    action, selector, value, step_description=desc,
                    role=role, field_type=field_type,
                )
                err_blob = str(mcp_result.get("error") or mcp_result.get("text") or "")
                if not mcp_result.get("success") and self._looks_like_mcp_protocol_glitch(err_blob):
                    if await self._recover_mcp_keeping_chrome(
                        f"step {step_order} MCP protocol glitch"
                    ):
                        mcp_result = await self._mcp_call_tool(
                            action, selector, value, step_description=desc,
                            role=role, field_type=field_type,
                        )
                        err_blob = str(
                            mcp_result.get("error") or mcp_result.get("text") or ""
                        )
                if (
                    not mcp_result.get("success")
                    and self._looks_like_dead_browser(err_blob)
                    and not self._looks_like_mcp_protocol_glitch(err_blob)
                ):
                    # Real browser death (CDP gone) → abort; else try one MCP recover
                    cdp_alive = bool(self._exec_cdp_http) and await self._is_exec_cdp_alive()
                    if cdp_alive and await self._recover_mcp_keeping_chrome(
                        f"step {step_order} hit dead MCP with live CDP"
                    ):
                        mcp_result = await self._mcp_call_tool(
                            action, selector, value, step_description=desc,
                            role=role, field_type=field_type,
                        )
                        result.success = mcp_result.get("success", False)
                        if not result.success:
                            result.error = (
                                mcp_result.get("error")
                                or mcp_result.get("text", "MCP execution failed")
                            )
                            result.screenshot_base64 = await self._mcp_screenshot_base64()
                    else:
                        result.error = await self._abort_run_for_closed_browser(
                            f"step {step_order} hit dead browser"
                        )
                        result.thinking = result.error
                        result.success = False
                else:
                    result.success = mcp_result.get("success", False)
                    if not result.success:
                        result.error = mcp_result.get("error") or mcp_result.get(
                            "text", "MCP execution failed"
                        )
                        result.screenshot_base64 = await self._mcp_screenshot_base64()
                    else:
                        # Successful evaluate (DOM probe) must carry the JS result
                        # back so the server can feed candidates to the next decide.
                        out_text = mcp_result.get("text")
                        if out_text:
                            result.text = str(out_text)[:24000]

        except Exception as e:
            err = str(e)
            if self._looks_like_mcp_protocol_glitch(err):
                if await self._recover_mcp_keeping_chrome(
                    f"Step {step_order} exception glitch: {err[:120]}"
                ):
                    result.error = f"MCP protocol glitch (recovered): {err[:160]}"
                else:
                    result.error = err
            elif self._looks_like_dead_browser(err) or "browser closed" in err.lower():
                result.error = await self._abort_run_for_closed_browser(
                    f"Step {step_order} exception: {err[:120]}"
                )
            else:
                result.error = err
            result.success = False
            self._emit_status('error')
            try:
                result.screenshot_base64 = await self._mcp_screenshot_base64()
            except Exception:
                pass

        result.duration_ms = (time.monotonic() - t_start) * 1000
        await self._send(
            WSMessageType.STEP_RESULT, msg.run_id, result.model_dump(),
        )

    async def _handle_observe(self, msg: WSMessage) -> None:
        """在客户端执行 observe 指令：获取页面 DOM/AX Tree 快照 + 截图。

        通过 self.send_result() 发回 Server，返回格式：
        {"success": ..., "snapshot": ..., "screenshot_b64": ..., "page_url": ..., "page_title": ...}
        """
        run_id = msg.run_id
        result: dict = {"success": False, "snapshot": "", "screenshot_b64": "", "page_url": "", "page_title": ""}

        try:
            if not self._mcp_process:
                raise RuntimeError("MCP subprocess not started")

            # 获取页面快照（15 秒超时保护）
            snapshot_result = await asyncio.wait_for(
                self._mcp_call_tool("snapshot", "", ""), timeout=15
            )
            snapshot_text = snapshot_result.get("text", "")
            result["snapshot"] = snapshot_text

            # 从快照文本中提取 page_url / page_title
            url_match = re.search(r"Page\s+URL:\s*(.+?)(?:\r?\n|$)", snapshot_text, re.IGNORECASE)
            title_match = re.search(r"Page\s+Title:\s*(.+?)(?:\r?\n|$)", snapshot_text, re.IGNORECASE)
            result["page_url"] = url_match.group(1).strip() if url_match else ""
            result["page_title"] = title_match.group(1).strip() if title_match else ""

            # 截图按需：默认不拍，失败举证走失败路径的独立截图
            want_shot = bool((msg.payload or {}).get("want_screenshot", False))
            shot_target = str((msg.payload or {}).get("screenshot_target") or "")
            shot_highlight = bool((msg.payload or {}).get("screenshot_highlight", False))
            if want_shot:
                screenshot_b64 = await self._mcp_screenshot_base64(
                    element_target=shot_target or None,
                    highlight=shot_highlight,
                )
            else:
                screenshot_b64 = ""
            result["screenshot_b64"] = screenshot_b64 or ""

            # 032 US6：上报 MCP 工具能力（browser_find 等按连接探测一次）
            caps = await self._get_mcp_caps()
            if caps:
                # 039：声明本客户端支持参数化固化脚本（回放时按组传 params）
                result["caps"] = list(caps) + ["compiled_script_params"]

            result["success"] = True
        except asyncio.TimeoutError:
            result["error"] = "Observe snapshot timed out after 15s"
            self._log_warning(f"Observe timeout for run {run_id}")
        except Exception as e:
            result["error"] = str(e)
            self._log_error(f"Observe failed for run {run_id}: {e}")

        await self.send_result(run_id, result)

    async def _handle_act(self, msg: WSMessage) -> None:
        """在客户端执行 MCP 操作（click、fill、goto 等）。

        从 msg.payload.tool_call 读取 action / selector / value，
        通过 self._mcp_call_tool 分发到对应 MCP 方法，执行后截图。
        通过 self.send_result() 发回 Server，返回格式：
        {"success": ..., "screenshot_b64": ..., "error": ...}
        """
        run_id = msg.run_id
        if getattr(self, "_cancel_requested", False):
            await self.send_result(run_id, {"success": False, "error": "已停止（用户取消）"})
            return
        p = msg.payload or {}
        tc = p.get("tool_call", {}) or p
        action = tc.get("action") or p.get("action") or ""
        selector = tc.get("selector") if "selector" in tc else (p.get("selector") or "")
        # 025-ref-click: element_desc 为人类可读描述（MCP 权限确认用）
        element_desc = (
            tc.get("element_desc")
            if "element_desc" in tc
            else (p.get("element_desc") or "")
        )
        value = tc.get("value") if "value" in tc else p.get("value")
        timeout_ms = tc.get("timeout_ms") or p.get("timeout_ms") or 30000
        # 032 US4：负向等待标记（等待【X】消失 → textGone）
        wait_mode = tc.get("wait_mode") if "wait_mode" in tc else p.get("wait_mode")
        # B5：verify 四件套的 role/type 字段
        role = tc.get("role") if "role" in tc else p.get("role")
        field_type = tc.get("field_type") if "field_type" in tc else p.get("field_type")
        # send_act 可能把 URL 放在 url 字段
        if not value:
            value = tc.get("url") or p.get("url")
        step_description = (
            p.get("description")
            or tc.get("step_description")
            or tc.get("description")
            or ""
        )

        result: dict = {"success": False, "screenshot_b64": "", "error": ""}

        try:
            if not self._mcp_process:
                raise RuntimeError("MCP subprocess not started")

            # Bridge / 顶层 action 也可能带上 error/done 控制信号
            if (action or "").lower() in ("error", "done"):
                result["success"] = (action or "").lower() == "done"
                result["error"] = (
                    "" if result["success"]
                    else (value or "LLM reported error for this step")
                )
                ss_b64 = await self._mcp_screenshot_base64()
                result["screenshot_b64"] = ss_b64 or ""
                await self.send_result(run_id, result)
                return

            if (action or "").lower() in ("upload", "browser_file_upload") and selector:
                # @playwright/mcp 的 file_upload 只作用于已打开的 file chooser：
                # 先点击文件输入框触发 chooser，再投喂路径。
                open_res = await self._mcp_call_tool(
                    "click", selector, "", step_description=step_description,
                    element_desc=element_desc, timeout_ms=timeout_ms,
                )
                if not open_res.get("success"):
                    raise RuntimeError(
                        open_res.get("error") or "file input click failed"
                    )
            mcp_result = await self._mcp_call_tool(
                action, selector, value, step_description=step_description,
                element_desc=element_desc, timeout_ms=timeout_ms,
                wait_mode=wait_mode,
            )
            result["success"] = mcp_result.get("success", False)
            if not result["success"]:
                result["error"] = mcp_result.get("error") or mcp_result.get("text", "MCP execution failed")
                # 仅失败截图：成功轮截图走 WS 又大又慢，且报告只保留失败图
                # 032 US3：服务端开启时优先元素级截图（目标存在时）+ 高亮；失败回退整页
                _el_mode = bool(p.get("element_screenshot")) and bool(selector)
                ss_b64 = await self._mcp_screenshot_base64(
                    element_target=(selector if _el_mode else None),
                    highlight=_el_mode,
                )
                result["screenshot_b64"] = ss_b64 or ""
            elif (action or "").lower() in (
                "console", "find", "network", "network_requests", "browser_network_requests",
                # B5：读取类动作结果文本回传（cookie/localstorage/verify/route_list 等）
                "cookie_list", "cookie_get", "localstorage_list", "localstorage_get",
                "sessionstorage_list", "sessionstorage_get",
                "verify_visible", "verify_text", "verify_value", "verify_list",
                "route_list", "route", "unroute", "network_state",
                "storage_state_save", "storage_state_restore",
                # 036：fetch 编排经既有 evaluate 序列驱动（bridge 读取结果文本）
                "evaluate",
            ):
                # 032 US2/US6 + B2：console 证据 / find 结果 / 网络证据文本回传
                # （成功路径默认不带 text）
                result["text"] = str(mcp_result.get("text") or "")
            elif (action or "").lower() in ("video_stop", "browser_stop_video"):
                # B2：视频证据回传（解析文件名 → 读取 base64；超限/缺失静默）
                try:
                    from core.run_evidence import (
                        find_newest_video,
                        parse_video_filename,
                        read_video_b64,
                    )

                    _fname = parse_video_filename(str(mcp_result.get("text") or ""))
                    _base = os.getcwd()
                    _path = os.path.join(_base, _fname) if _fname else None
                    if not (_path and os.path.isfile(_path)):
                        _path = find_newest_video(_base, prefix="vt_run_")
                    _b64 = read_video_b64(_path) if _path else None
                    if _b64:
                        result["file_b64"] = _b64
                        result["file_name"] = os.path.basename(_path)
                except Exception as _ve:
                    self._log_error(f"video evidence read failed: {_ve}")
        except Exception as e:
            result["error"] = str(e)
            result["success"] = False
            self._log_error(f"Act failed for run {run_id} (action={action}): {e}")
            # 异常时同样尝试截图（032 US3：元素级优先，失败回退整页）
            try:
                _el_mode = bool(p.get("element_screenshot")) and bool(selector)
                ss_b64 = await self._mcp_screenshot_base64(
                    element_target=(selector if _el_mode else None),
                    highlight=_el_mode,
                )
                result["screenshot_b64"] = ss_b64 or ""
            except Exception:
                pass

        await self.send_result(run_id, result)

    # ---- Recording handlers ----

    async def _start_chrome_with_cdp(self, headless: bool, target_url: str = "") -> Optional[str]:
        """Start Chrome directly with CDP debugging for remote recording.

        Returns CDP WebSocket URL with agent's LAN IP (e.g.
        ws://192.168.x.x:PORT/...) so the server can connect across the LAN.
        """
        # Find chrome binary (same search order as _start_mcp)
        _pkg_root = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.dirname(__file__))
        _search_roots = [_pkg_root]
        if getattr(sys, 'frozen', False):
            _search_roots.append(os.path.dirname(_pkg_root))  # parent of dist/
        _chrome_exe = None
        for _root in _search_roots:
            _candidate = os.path.join(_root, 'chromium', 'chrome-win64', 'chrome.exe')
            if os.path.isfile(_candidate):
                _chrome_exe = _candidate
                break
            _candidate = os.path.join(_root, 'chrome-win64', 'chrome.exe')
            if os.path.isfile(_candidate):
                _chrome_exe = _candidate
                break
        if not _chrome_exe:
            for _p in [
                'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
                'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
            ]:
                if os.path.isfile(_p):
                    _chrome_exe = _p
                    break
        if not _chrome_exe:
            raise RuntimeError("Chrome binary not found")

        import tempfile, socket
        # Use fixed port 9222 so firewall rules can be applied
        cdp_port = 0
        user_data_dir = tempfile.mkdtemp(prefix="voyan_cdp_")
        proc_kwargs = dict(
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        if sys.platform != 'win32':
            proc_kwargs['preexec_fn'] = os.setsid

        chrome_args = [
            _chrome_exe,
            f'--remote-debugging-port={cdp_port}',
            f'--user-data-dir={user_data_dir}',
            '--no-first-run', '--no-default-browser-check',
            '--no-sandbox', '--disable-gpu',
            '--disable-popup-blocking',
            '--disable-features=ChromeWhatsNewUI,ChromeWhatsNew',
            '--disable-sync', '--disable-background-networking',
            '--disable-default-apps', '--disable-extensions',
        ]
        if headless:
            chrome_args.append('--headless=new')
        else:
            chrome_args.append('--start-maximized')

        self._chrome_user_data_dir = user_data_dir
        self._chrome_process = await asyncio.create_subprocess_exec(
            *chrome_args, **proc_kwargs,
        )

        # Read actual port from DevToolsActivePort (Chrome writes it after start)
        active_port_file = os.path.join(user_data_dir, 'DevToolsActivePort')
        actual_port = None
        for _attempt in range(30):
            await asyncio.sleep(0.5)
            try:
                with open(active_port_file) as f:
                    actual_port = int(f.readline().strip())
                break
            except (OSError, ValueError):
                continue
        if actual_port is None:
            raise RuntimeError("Chrome did not write DevToolsActivePort in time")

        # Check Chrome still alive and dump any startup output
        if self._chrome_process.returncode is not None:
            stdout, _ = await self._chrome_process.communicate()
            output = stdout.decode('utf-8', errors='replace') if stdout else '(empty)'
            raise RuntimeError(f"Chrome exited prematurely with code {self._chrome_process.returncode}. Output: {output[:500]}")

        # Chrome only listens on 127.0.0.1 (--remote-debugging-address often ignored on Windows).
        # Start a local TCP proxy on 0.0.0.0 so the server can connect across subnets.
        _proxy_port = actual_port + 1
        _proxy_server = await asyncio.start_server(
            lambda r, w: _pipe(r, w, '127.0.0.1', actual_port),
            host='0.0.0.0', port=_proxy_port,
        )
        self._proxy_server = _proxy_server
        logger.info(f"CDP proxy listening on 0.0.0.0:{_proxy_port} → 127.0.0.1:{actual_port}")

        try:
            # Poll /json/version for the full WS URL using async HTTP
            import httpx
            async with httpx.AsyncClient() as client:
                for _attempt in range(20):
                    await asyncio.sleep(0.5)
                    try:
                        resp = await client.get(f'http://127.0.0.1:{actual_port}/json/version', timeout=2)
                        data = resp.json()
                        ws_url = data.get('webSocketDebuggerUrl')
                        if ws_url:
                            logger.info(f"Chrome CDP ready (browser): {ws_url}")
                            break
                    except Exception:
                        continue
                else:
                    raise RuntimeError("Chrome CDP endpoint did not start in time")

                # Create a page target via CDP and get the page-level WS URL
                # Prefer reusing existing blank page to avoid extra tab
                import websockets as _ws
                try:
                    async with _ws.connect(ws_url) as _cdp:
                        # 先查已有页面，避免创建多余标签页
                        await _cdp.send(json.dumps({
                            "id": 1, "method": "Target.getTargets",
                        }))
                        resp_msg = json.loads(await _cdp.recv())
                        targets = resp_msg.get("result", {}).get("targetInfos", [])
                        target_id = None
                        for t in targets:
                            if t.get("type") == "page":
                                target_id = t["targetId"]
                                break
                        # 无已有页面时才创建新页面
                        if not target_id:
                            await _cdp.send(json.dumps({
                                "id": 2, "method": "Target.createTarget",
                                "params": {"url": target_url or "about:blank"},
                            }))
                            resp_msg = json.loads(await _cdp.recv())
                            target_id = resp_msg.get("result", {}).get("targetId")
                        elif target_url:
                            # 复用已有空白页面 - 连接到页面级 WS 后导航
                            page_ws_url = f"ws://127.0.0.1:{_proxy_port}/devtools/page/{target_id}"
                            try:
                                async with _ws.connect(page_ws_url) as page_cdp:
                                    await page_cdp.send(json.dumps({
                                        "id": 1, "method": "Page.navigate",
                                        "params": {"url": target_url},
                                    }))
                                    # 等待导航开始响应
                                    try:
                                        await asyncio.wait_for(page_cdp.recv(), timeout=10)
                                    except asyncio.TimeoutError:
                                        logger.warning("Page.navigate response timeout, continuing anyway")
                            except Exception as e:
                                logger.warning(f"Failed to navigate on reused page: {e}")
                        if target_id:
                            page_ws = f"ws://127.0.0.1:{_proxy_port}/devtools/page/{target_id}"
                            logger.info(f"Page target acquired: {page_ws}")
                            ws_url = page_ws
                except Exception as exc:
                    logger.warning(f"Failed to create page target via CDP: {exc}")

                ws_url = ws_url.replace('127.0.0.1', self.ip_address)
                logger.info(f"CDP page WS URL: {ws_url}")
                return ws_url
        except Exception:
            # Clean up Chrome and proxy on failure
            if self._chrome_process:
                self._chrome_process.kill()
                try:
                    await asyncio.wait_for(self._chrome_process.wait(), timeout=5)
                except Exception:
                    pass
            if self._proxy_server:
                self._proxy_server.close()
                self._proxy_server = None
            raise

    async def _handle_recording_start(self, msg: WSMessage):
        """Start Chrome with CDP for recording. Returns CDP URL to server."""
        payload = msg.payload or {}
        url = payload.get("url", "")
        headless = payload.get("headless", False)
        self._log_info(f"Recording start — url={url}")

        try:
            cdp_url = await self._start_chrome_with_cdp(headless, url)
            self._cdp_url = cdp_url
            self._is_recording = True

            await self._send(WSMessageType.RECORDING_READY, msg.run_id, {
                "status": "ready",
                "cdp_url": cdp_url,
                "browser_type": "chromium",
            })
        except Exception as e:
            self._log_error(f"Recording start failed: {e}")
            self._emit_status('error')
            await self._send(WSMessageType.ERROR, msg.run_id, {"message": f"Recording start failed: {e}"})

    async def _handle_recording_stop(self, msg: WSMessage):
        """Kill the CDP Chrome process. Events were already captured server-side."""
        self._log_info("Recording stop — killing CDP Chrome")
        self._is_recording = False
        if self._chrome_process:
            try:
                if sys.platform != 'win32' and self._chrome_process.pid:
                    os.killpg(os.getpgid(self._chrome_process.pid), 9)
                else:
                    self._chrome_process.kill()
                await asyncio.wait_for(self._chrome_process.wait(), timeout=5)
            except Exception:
                try:
                    self._chrome_process.kill()
                except Exception:
                    pass
        # Close CDP TCP proxy
        if self._proxy_server:
            self._proxy_server.close()
            self._proxy_server = None

        # Clean up user data dir
        if hasattr(self, '_chrome_user_data_dir') and self._chrome_user_data_dir:
            import shutil
            try:
                shutil.rmtree(self._chrome_user_data_dir, ignore_errors=True)
            except Exception:
                pass
        self._cdp_url = None
        await self._send(WSMessageType.RECORDING_READY, msg.run_id, {"status": "stopped"})
