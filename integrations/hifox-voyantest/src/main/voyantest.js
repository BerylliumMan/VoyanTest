"use strict";

/**
 * VoyanTest UI automation embedded in HiFox.
 *
 * Loaded by the patched `main/index.js` after HiFox's own main bundle has been
 * required. It adds:
 *   - IPC handlers under the `voyantest:*` namespace
 *   - a WebContentsView overlay attached to HiFox's main window that renders
 *     VoyanTest pages inside the HiFox window (no browser tab, no address bar)
 *   - a local error page when the VoyanTest backend cannot be reached
 *   - persisted backend URL in <userData>/voyantest.json
 *
 * The module intentionally uses only stock Electron APIs and is defensive:
 * every handler catches its own errors so a VoyanTest failure can never crash
 * HiFox.
 */

const { app, BrowserWindow, WebContentsView, ipcMain } = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const http = require("node:http");
const https = require("node:https");

const DEFAULT_BASE_URL = "http://127.0.0.1:8002";
const WINDOW_TITLE = "HiFox · UI 自动化";
const LOG_PREFIX = "[VoyanTest/HiFox]";
const MIN_MAIN_WINDOW_WIDTH = 700;

const ROUTES = {
  recordings: "recordings",
  cases: "testcases/functional",
  execution: "execution_center",
  reports: "reports",
  dashboard: "dashboard",
};

let installed = false;
let configCache = null;
let overlayView = null;
let ownerWindow = null;
let overlayOpen = false;
let overlayAttached = false;
let previousTitle = "HiFox";
let overlayRoute = null;

function log(...args) {
  try {
    console.log(LOG_PREFIX, ...args);
  } catch (_) {
    /* ignore */
  }
}

function warn(...args) {
  try {
    console.warn(LOG_PREFIX, ...args);
  } catch (_) {
    /* ignore */
  }
}

function normalizeRoute(route) {
  if (typeof route !== "string") return "recordings";
  const cleaned = route.trim().replace(/^\/+|\/+$/g, "");
  if (ROUTES[cleaned]) return ROUTES[cleaned];
  if (/^[a-z0-9_/-]+$/i.test(cleaned)) return cleaned;
  return "recordings";
}

function normalizeBaseUrl(raw) {
  if (typeof raw !== "string") return null;
  let value = raw.trim();
  if (!value) return null;
  if (!/^https?:\/\//i.test(value)) value = "http://" + value;
  try {
    const url = new URL(value);
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    if (!url.hostname) return null;
    url.hash = "";
    url.search = "";
    const pathname = url.pathname.replace(/\/+$/, "");
    return url.origin + pathname;
  } catch (_) {
    return null;
  }
}

function joinUrl(baseUrl, route) {
  return String(baseUrl).replace(/\/+$/, "") + "/" + String(route).replace(/^\/+/, "");
}

function configPath() {
  const dir = app.getPath("userData");
  return path.join(dir, "voyantest.json");
}

function getConfig() {
  if (configCache) return configCache;
  let baseUrl = normalizeBaseUrl(process.env.VOYANTEST_URL) || DEFAULT_BASE_URL;
  try {
    const file = configPath();
    if (fs.existsSync(file)) {
      const parsed = JSON.parse(fs.readFileSync(file, "utf8"));
      const fromFile = normalizeBaseUrl(parsed && parsed.baseUrl);
      if (fromFile) baseUrl = fromFile;
    }
  } catch (err) {
    warn("读取 voyantest.json 失败:", err && err.message);
  }
  configCache = { baseUrl };
  return configCache;
}

function saveConfig(baseUrl) {
  const file = configPath();
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const payload = JSON.stringify({ baseUrl, updatedAt: new Date().toISOString() }, null, 2);
  fs.writeFileSync(file, payload + "\n", "utf8");
  configCache = { baseUrl };
  log("已保存后端地址:", baseUrl, "->", file);
}

function probeServer(baseUrl) {
  return new Promise((resolve) => {
    let url;
    try {
      url = new URL(baseUrl);
    } catch (_) {
      resolve({ ok: false, error: "URL 无效" });
      return;
    }
    const client = url.protocol === "https:" ? https : http;
    let settled = false;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      resolve(result);
    };
    let req;
    try {
      req = client.request(
        url,
        {
          method: "GET",
          timeout: 2500,
          headers: { "User-Agent": "HiFox-VoyanTest-Integration/0.1" },
        },
        (res) => {
          res.resume();
          finish({
            ok: res.statusCode >= 200 && res.statusCode < 400,
            status: res.statusCode,
            url: baseUrl,
          });
        }
      );
    } catch (err) {
      finish({ ok: false, error: (err && err.message) || String(err), url: baseUrl });
      return;
    }
    req.on("timeout", () => {
      try {
        req.destroy(new Error("连接超时"));
      } catch (_) {
        /* ignore */
      }
    });
    req.on("error", (err) => {
      finish({ ok: false, error: (err && err.message) || String(err), url: baseUrl });
    });
    req.end();
  });
}

function escapeHtml(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function buildErrorPage(baseUrl, targetUrl, detail) {
  const safeBase = escapeHtml(baseUrl);
  const safeTarget = escapeHtml(targetUrl);
  const safeDetail = escapeHtml(detail || "无法连接到服务");
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>VoyanTest 未连接</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; }
  body {
    display: flex; align-items: center; justify-content: center;
    background: #0a0f1c; color: #e5e7eb;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif;
  }
  .card {
    width: min(560px, calc(100vw - 48px)); padding: 34px 34px 28px;
    border: 1px solid #1f2a3d; border-radius: 20px;
    background: linear-gradient(160deg, #111827 0%, #0b1220 100%);
    box-shadow: 0 24px 80px rgba(0, 0, 0, 0.45);
  }
  .badge {
    display: inline-flex; align-items: center; gap: 8px;
    padding: 5px 10px; border-radius: 999px;
    background: rgba(239, 68, 68, 0.12); color: #fca5a5;
    font-size: 12px; font-weight: 600; letter-spacing: 0.02em;
  }
  .badge i { width: 7px; height: 7px; border-radius: 50%; background: #f87171; display: inline-block; }
  h1 { margin: 18px 0 8px; font-size: 24px; letter-spacing: -0.01em; color: #f9fafb; }
  p { margin: 0 0 10px; color: #9ca3af; font-size: 14px; line-height: 1.65; }
  code {
    display: block; margin: 12px 0; padding: 10px 12px; border-radius: 10px;
    background: #050a15; border: 1px solid #1e293b; color: #a7f3d0;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 12.5px; word-break: break-all;
  }
  .detail { color: #f87171; font-size: 12.5px; margin-bottom: 18px; }
  .actions { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 20px; }
  a, button {
    appearance: none; border: 0; cursor: pointer; text-decoration: none;
    border-radius: 10px; padding: 10px 16px; font-size: 13px; font-weight: 600;
    font-family: inherit;
  }
  a.primary { background: #22c55e; color: #052e16; }
  a.primary:hover { background: #4ade80; }
  .ghost { background: #111827; color: #d1d5db; border: 1px solid #263244; }
  .ghost:hover { background: #1f2937; }
  .hint { margin-top: 18px; font-size: 12px; color: #6b7280; line-height: 1.6; }
  .brand { display: flex; align-items: center; gap: 9px; margin-top: 24px; padding-top: 16px; border-top: 1px solid #1a2434; color: #6b7280; font-size: 11.5px; }
  .brand b { color: #9ca3af; font-weight: 600; }
  .brand span.dot { width: 5px; height: 5px; border-radius: 50%; background: #4b5563; display: inline-block; }
</style>
</head>
<body>
  <main class="card">
    <span class="badge"><i></i>无法连接 VoyanTest</span>
    <h1>UI 自动化模块暂时打不开</h1>
    <p>已尝试打开 <strong>${safeTarget}</strong>，但没有收到 VoyanTest 服务的响应。请确认服务已启动，或检查后端地址是否正确。</p>
    <code>${safeBase}</code>
    <div class="detail">${safeDetail}</div>
    <div class="actions">
      <a class="primary" href="${safeTarget}">重试加载</a>
    </div>
    <div class="hint">点击右下角「返回 HiFox」可回到 HiFox 主界面；也可以在主界面右下角「UI 自动化」面板中打开「后端设置」，修改 VoyanTest 服务地址。</div>
    <div class="brand"><b>VoyanTest</b><span class="dot"></span><span>嵌入式 UI 自动化</span><span class="dot"></span><span>HiFox × VoyanTest</span></div>
  </main>
</body>
</html>`;
}

function getMainWindow() {
  const windows = BrowserWindow.getAllWindows().filter((w) => w && !w.isDestroyed());
  if (!windows.length) return null;
  // Prefer the large HiFox main window over tray popovers / auxiliary windows.
  const large = windows.filter((w) => {
    const [width, height] = w.getContentSize();
    return width >= MIN_MAIN_WINDOW_WIDTH && height >= 420;
  });
  const pool = large.length ? large : windows;
  const visible = pool.filter((w) => w.isVisible());
  return visible[0] || pool[pool.length - 1] || null;
}

function ensureOverlayView() {
  if (overlayView && !overlayView.webContents.isDestroyed()) return overlayView;
  const preloadPath = path.join(__dirname, "..", "preload", "voyantest-overlay.js");
  overlayView = new WebContentsView({
    webPreferences: {
      preload: preloadPath,
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      spellcheck: false,
      safeDialogs: true,
    },
  });
  const wc = overlayView.webContents;
  wc.on("did-fail-load", (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
    if (!isMainFrame) return;
    if (errorCode === -3) return; // aborted (navigation superseded)
    const target = validatedURL || "";
    if (target.startsWith("data:")) return;
    const { baseUrl } = getConfig();
    const html = buildErrorPage(baseUrl, target || baseUrl, `${errorDescription || "加载失败"} (${errorCode})`);
    wc.loadURL("data:text/html;charset=utf-8," + encodeURIComponent(html)).catch(() => {});
  });
  wc.on("before-input-event", (event, input) => {
    if (input.type !== "keyDown") return;
    if (input.control && input.shift && String(input.key).toLowerCase() === "u") {
      event.preventDefault();
      closeOverlay();
    }
  });
  wc.on("render-process-gone", (_event, details) => {
    warn("overlay 渲染进程退出:", details && details.reason);
  });
  wc.setWindowOpenHandler(({ url }) => {
    // Keep external popups inside the overlay so the user never loses the
    // embedded context; only http(s) URLs are followed.
    if (/^https?:\/\//i.test(url)) {
      wc.loadURL(url).catch(() => {});
    }
    return { action: "deny" };
  });
  return overlayView;
}

function syncOverlayBounds(win) {
  if (!ownerWindow || ownerWindow !== win || !overlayView) return;
  if (ownerWindow.isDestroyed() || overlayView.webContents.isDestroyed()) return;
  try {
    const [width, height] = ownerWindow.getContentSize();
    overlayView.setBounds({ x: 0, y: 0, width: Math.max(1, width), height: Math.max(1, height) });
  } catch (err) {
    warn("调整 overlay 尺寸失败:", err && err.message);
  }
}

function attachOverlay(win) {
  const view = ensureOverlayView();
  if (ownerWindow && ownerWindow !== win && !ownerWindow.isDestroyed()) {
    try {
      ownerWindow.contentView.removeChildView(view);
    } catch (_) {
      /* ignore */
    }
  }
  ownerWindow = win;
  if (!overlayAttached) {
    try {
      win.contentView.addChildView(view);
      overlayAttached = true;
    } catch (err) {
      warn("挂载 overlay 失败:", err && err.message);
      return false;
    }
  }
  const sync = () => syncOverlayBounds(win);
  for (const evt of ["resize", "maximize", "unmaximize", "restore", "enter-full-screen", "leave-full-screen"]) {
    try {
      win.on(evt, sync);
    } catch (_) {
      /* ignore */
    }
  }
  win.once("closed", () => {
    if (ownerWindow === win) {
      overlayOpen = false;
      overlayAttached = false;
      ownerWindow = null;
      overlayRoute = null;
      if (overlayView && !overlayView.webContents.isDestroyed()) {
        try {
          overlayView.webContents.close();
        } catch (_) {
          /* ignore */
        }
      }
      overlayView = null;
    }
  });
  syncOverlayBounds(win);
  return true;
}

function detachOverlay() {
  if (!overlayAttached || !overlayView) return;
  if (ownerWindow && !ownerWindow.isDestroyed()) {
    try {
      ownerWindow.contentView.removeChildView(overlayView);
    } catch (err) {
      warn("移除 overlay 失败:", err && err.message);
    }
  }
  overlayAttached = false;
}

function openOverlay(win, route) {
  if (!win || win.isDestroyed()) {
    return { ok: false, error: "未找到 HiFox 主窗口" };
  }
  const normalized = normalizeRoute(route);
  const { baseUrl } = getConfig();
  const target = joinUrl(baseUrl, normalized);
  const view = ensureOverlayView();
  if (!overlayOpen || ownerWindow !== win) {
    previousTitle = win.getTitle() || "HiFox";
    if (!attachOverlay(win)) {
      return { ok: false, error: "无法在主窗口中挂载 VoyanTest 视图" };
    }
    overlayOpen = true;
    syncOverlayBounds(win);
    try {
      win.setTitle(WINDOW_TITLE);
    } catch (_) {
      /* ignore */
    }
  } else {
    syncOverlayBounds(win);
  }
  overlayRoute = normalized;
  log("打开 overlay:", target);
  const current = view.webContents.getURL();
  if (current !== target) {
    view.webContents.loadURL(target).catch((err) => {
      if (err && err.code !== "ERR_ABORTED") warn("加载 overlay 失败:", err && err.message);
    });
  }
  try {
    view.webContents.focus();
  } catch (_) {
    /* ignore */
  }
  return { ok: true, url: target, route: normalized };
}

function closeOverlay() {
  if (!overlayOpen) return { ok: true };
  overlayOpen = false;
  overlayRoute = null;
  detachOverlay();
  if (ownerWindow && !ownerWindow.isDestroyed()) {
    try {
      ownerWindow.setTitle(previousTitle || "HiFox");
    } catch (_) {
      /* ignore */
    }
    try {
      ownerWindow.focus();
    } catch (_) {
      /* ignore */
    }
  }
  log("overlay 已关闭");
  return { ok: true };
}

function registerIpc() {
  ipcMain.handle("voyantest:config", () => {
    try {
      return { ...getConfig() };
    } catch (err) {
      return { baseUrl: DEFAULT_BASE_URL, error: (err && err.message) || String(err) };
    }
  });

  ipcMain.handle("voyantest:test", async (_event, payload) => {
    const raw = payload && payload.url;
    const candidate = normalizeBaseUrl(raw != null ? raw : getConfig().baseUrl);
    if (!candidate) return { ok: false, error: "请输入有效的 http(s) 地址" };
    return probeServer(candidate);
  });

  ipcMain.handle("voyantest:set-url", async (_event, payload) => {
    const candidate = normalizeBaseUrl(payload && payload.url);
    if (!candidate) return { ok: false, error: "请输入有效的 http(s) 地址" };
    try {
      saveConfig(candidate);
      return { ok: true, baseUrl: candidate };
    } catch (err) {
      return { ok: false, error: "保存配置失败: " + ((err && err.message) || String(err)) };
    }
  });

  ipcMain.handle("voyantest:open", (event, payload) => {
    try {
      const senderWindow = BrowserWindow.fromWebContents(event.sender);
      const senderLarge = senderWindow && !senderWindow.isDestroyed() && senderWindow.getContentSize()[0] >= MIN_MAIN_WINDOW_WIDTH;
      const win = (senderLarge && senderWindow) || getMainWindow() || senderWindow;
      return openOverlay(win, payload && payload.path);
    } catch (err) {
      warn("打开 overlay 异常:", err && err.stack);
      return { ok: false, error: (err && err.message) || String(err) };
    }
  });

  ipcMain.handle("voyantest:close", () => {
    try {
      return closeOverlay();
    } catch (err) {
      warn("关闭 overlay 异常:", err && err.message);
      return { ok: false, error: (err && err.message) || String(err) };
    }
  });

  ipcMain.handle("voyantest:state", () => {
    try {
      return {
        open: overlayOpen,
        route: overlayRoute,
        baseUrl: getConfig().baseUrl,
      };
    } catch (_) {
      return { open: overlayOpen, route: overlayRoute, baseUrl: DEFAULT_BASE_URL };
    }
  });
}

function install() {
  if (installed) return;
  installed = true;
  try {
    registerIpc();
    app.whenReady().then(() => {
      try {
        // Warm the config cache so app.getPath("userData") is used after ready.
        getConfig();
      } catch (err) {
        warn("初始化配置失败:", err && err.message);
      }
    });
    log("VoyanTest 集成已加载（Electron " + process.versions.electron + "）");
  } catch (err) {
    warn("VoyanTest 集成初始化失败:", err && err.stack);
  }
}

module.exports = { install };
