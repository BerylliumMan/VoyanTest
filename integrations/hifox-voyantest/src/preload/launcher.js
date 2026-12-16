/* VoyanTest launcher for the HiFox main window.
 *
 * Appended to HiFox's preload/index.js by scripts/patch.cjs. Runs in the
 * isolated preload world, so page scripts cannot call ipcRenderer directly.
 * Renders a shadow-DOM floating launcher + menu (no CSS leakage either way).
 */
;(function () {
  "use strict";

  var HOST_ID = "vt-hifox-launcher";
  var DEFAULT_URL = "http://127.0.0.1:8002";

  function isHiFoxPage() {
    try {
      if (window.top !== window) return false;
      var host = String(location.hostname || "").toLowerCase();
      if (!(host === "hifox.com" || host.endsWith(".hifox.com"))) return false;
      if (document.getElementById(HOST_ID)) return false;
      // HiFox's tray popover / tiny helper windows must not get the button.
      if (window.innerWidth < 700 || window.innerHeight < 420) return false;
      return true;
    } catch (e) {
      return false;
    }
  }

  function mount() {
    if (!isHiFoxPage()) return;
    var ipc;
    try {
      ipc = require("electron").ipcRenderer;
    } catch (e) {
      return;
    }
    if (!ipc || !document.body) return;

    var state = {
      open: false,
      view: "main",
      url: DEFAULT_URL,
      online: null, // true | false | null(checking)
      statusDetail: "",
      testing: false,
      opened: false,
    };

    var host = document.createElement("div");
    host.id = HOST_ID;
    host.setAttribute("data-voyantest", "launcher");
    var shadow;
    try {
      shadow = host.attachShadow({ mode: "open" });
    } catch (e) {
      return;
    }

    var ICONS = {
      mark:
        '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.2v13.6a1 1 0 0 0 1.52.85l10.2-6.8a1 1 0 0 0 0-1.7L9.52 4.35A1 1 0 0 0 8 5.2Z" fill="currentColor"/></svg>',
      record:
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.2"/><circle cx="12" cy="12" r="3.2" fill="currentColor" stroke="none"/></svg>',
      cases:
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4.5" y="4" width="15" height="16" rx="3"/><path d="M8.5 9h7M8.5 13h7M8.5 17h4"/></svg>',
      run:
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M10 8.6l5 3.4-5 3.4V8.6Z" fill="currentColor" stroke="none"/></svg>',
      report:
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.5 19.5h15"/><path d="M7.5 16v-4.2M12 16V6.5M16.5 16v-6.8"/></svg>',
      close:
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>',
      gear:
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3.1"/><path d="M19.2 13.5a7.8 7.8 0 0 0 0-3l1.6-1.2-1.7-3-1.9.8a7.7 7.7 0 0 0-2.6-1.5L14.3 3h-3.5l-.3 2.6A7.7 7.7 0 0 0 7.9 7.1l-1.9-.8-1.7 3 1.6 1.2a7.8 7.8 0 0 0 0 3l-1.6 1.2 1.7 3 1.9-.8a7.7 7.7 0 0 0 2.6 1.5l.3 2.6h3.5l.3-2.6a7.7 7.7 0 0 0 2.6-1.5l1.9.8 1.7-3-1.6-1.2Z"/></svg>',
      arrow:
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>',
      back:
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>',
    };

    shadow.innerHTML = [
      "<style>",
      ":host{all:initial}",
      ".vt-root{position:fixed;right:0;bottom:0;z-index:2147483000;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans SC','PingFang SC','Microsoft YaHei',sans-serif;font-size:14px;line-height:1.45;color:#111827;text-align:left;-webkit-font-smoothing:antialiased}",
      ".vt-root *,.vt-root *::before,.vt-root *::after{box-sizing:border-box}",
      ".vt-root [hidden]{display:none!important}",
      ".vt-panel{position:fixed;right:22px;bottom:80px;width:356px;max-width:calc(100vw - 32px);background:#fff;border:1px solid rgba(15,23,42,.08);border-radius:18px;box-shadow:0 24px 64px rgba(2,6,23,.22),0 2px 8px rgba(2,6,23,.08);overflow:hidden;animation:vt-rise .16s ease-out;transform-origin:100% 100%}",
      "@keyframes vt-rise{from{opacity:0;transform:translateY(8px) scale(.98)}to{opacity:1;transform:translateY(0) scale(1)}}",
      ".vt-head{display:flex;align-items:flex-start;justify-content:space-between;gap:10px;padding:17px 16px 14px 18px;background:linear-gradient(135deg,#f0fdf4 0%,#ffffff 72%);border-bottom:1px solid #f1f5f9}",
      ".vt-head-brand{display:flex;align-items:center;gap:11px;min-width:0}",
      ".vt-mark{width:36px;height:36px;flex:none;border-radius:11px;display:grid;place-items:center;color:#34d399;background:linear-gradient(145deg,#0b1f17,#123a2a);box-shadow:inset 0 1px 0 rgba(255,255,255,.12)}",
      ".vt-mark svg{width:19px;height:19px}",
      ".vt-eyebrow{font-size:9.5px;font-weight:700;letter-spacing:.09em;text-transform:uppercase;color:#15803d;white-space:nowrap}",
      ".vt-title{font-size:17px;font-weight:700;color:#0f172a;letter-spacing:-.01em;margin-top:1px;white-space:nowrap}",
      ".vt-head-actions{display:flex;align-items:center;gap:2px;flex:none}",
      ".vt-icon-btn{appearance:none;border:0;background:transparent;color:#64748b;width:28px;height:28px;border-radius:8px;display:grid;place-items:center;cursor:pointer;padding:0;transition:background .12s,color .12s}",
      ".vt-icon-btn:hover{background:#f1f5f9;color:#0f172a}",
      ".vt-icon-btn:focus-visible{outline:2px solid #86efac;outline-offset:1px}",
      ".vt-icon-btn svg{width:15px;height:15px}",
      ".vt-main{padding:8px}",
      ".vt-item{appearance:none;border:0;background:transparent;display:flex;align-items:center;gap:11px;width:100%;padding:9px 10px;border-radius:12px;cursor:pointer;text-align:left;color:inherit;font:inherit;transition:background .12s}",
      ".vt-item:hover{background:#f8fafc}",
      ".vt-item:active{background:#f1f5f9}",
      ".vt-item:focus-visible{outline:2px solid #86efac;outline-offset:-1px}",
      ".vt-item-icon{width:34px;height:34px;flex:none;border-radius:10px;display:grid;place-items:center}",
      ".vt-item-icon svg{width:17px;height:17px}",
      ".vt-item--record .vt-item-icon{background:#fef2f2;color:#ef4444}",
      ".vt-item--cases .vt-item-icon{background:#eff6ff;color:#3b82f6}",
      ".vt-item--run .vt-item-icon{background:#f0fdf4;color:#16a34a}",
      ".vt-item--report .vt-item-icon{background:#fff7ed;color:#f59e0b}",
      ".vt-item-text{min-width:0;flex:1}",
      ".vt-item-title{display:block;font-size:13.5px;font-weight:600;color:#0f172a;letter-spacing:-.005em}",
      ".vt-item-desc{display:block;font-size:11.5px;color:#64748b;margin-top:1px;line-height:1.35}",
      ".vt-item-arrow{flex:none;color:#cbd5e1;display:grid;place-items:center;transition:transform .12s,color .12s}",
      ".vt-item-arrow svg{width:14px;height:14px}",
      ".vt-item:hover .vt-item-arrow{color:#64748b;transform:translateX(2px)}",
      ".vt-status-row{display:flex;align-items:center;gap:8px;margin:5px 8px 3px;padding:9px 10px;border-radius:10px;background:#f8fafc;font-size:11.5px;color:#64748b}",
      ".vt-dot{width:7px;height:7px;border-radius:50%;flex:none;background:#94a3b8;transition:background .15s,box-shadow .15s}",
      ".vt-dot.is-online{background:#22c55e;box-shadow:0 0 0 3px rgba(34,197,94,.14)}",
      ".vt-dot.is-offline{background:#ef4444;box-shadow:0 0 0 3px rgba(239,68,68,.12)}",
      ".vt-dot.is-checking{background:#94a3b8;animation:vt-pulse 1.1s ease-in-out infinite}",
      "@keyframes vt-pulse{0%,100%{opacity:.45}50%{opacity:1}}",
      ".vt-status-text{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
      ".vt-status-link{appearance:none;border:0;background:transparent;color:#475569;font:inherit;font-weight:600;font-size:11.5px;cursor:pointer;padding:2px 4px;border-radius:6px;flex:none}",
      ".vt-status-link:hover{color:#0f172a;background:#eef2f7}",
      ".vt-foot{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:9px 18px 11px;border-top:1px solid #f1f5f9;font-size:10.5px;color:#94a3b8;letter-spacing:.01em}",
      ".vt-foot b{font-weight:600;color:#64748b}",
      ".vt-settings{padding:14px 16px 8px}",
      ".vt-settings-head{display:flex;align-items:center;gap:8px;margin-bottom:12px}",
      ".vt-back{appearance:none;border:0;background:transparent;color:#475569;display:inline-flex;align-items:center;gap:3px;padding:4px 6px 4px 2px;border-radius:7px;cursor:pointer;font:inherit;font-size:12.5px;font-weight:600}",
      ".vt-back:hover{background:#f1f5f9;color:#0f172a}",
      ".vt-back svg{width:14px;height:14px}",
      ".vt-settings-title{font-size:13px;font-weight:700;color:#0f172a}",
      ".vt-label{display:block;font-size:11.5px;font-weight:600;color:#475569;margin-bottom:5px}",
      ".vt-input{display:block;width:100%;height:38px;padding:0 11px;border-radius:10px;border:1px solid #e2e8f0;background:#fff;color:#0f172a;font:inherit;font-size:12.5px;outline:none;transition:border-color .12s,box-shadow .12s}",
      ".vt-input::placeholder{color:#94a3b8}",
      ".vt-input:focus{border-color:#22c55e;box-shadow:0 0 0 3px rgba(34,197,94,.14)}",
      ".vt-hint{font-size:11px;color:#94a3b8;line-height:1.5;margin-top:6px}",
      ".vt-actions{display:flex;justify-content:flex-end;gap:8px;margin-top:12px}",
      ".vt-btn{appearance:none;border:0;border-radius:9px;height:34px;padding:0 13px;font:inherit;font-size:12px;font-weight:600;cursor:pointer;transition:background .12s,opacity .12s}",
      ".vt-btn:disabled{opacity:.55;cursor:default}",
      ".vt-btn--ghost{background:#f1f5f9;color:#334155}",
      ".vt-btn--ghost:hover:not(:disabled){background:#e2e8f0}",
      ".vt-btn--primary{background:#0b1220;color:#f8fafc}",
      ".vt-btn--primary:hover:not(:disabled){background:#1e293b}",
      ".vt-test-result{margin:10px 0 2px;padding:8px 10px;border-radius:9px;font-size:11.5px;line-height:1.4;background:#f8fafc;color:#475569;word-break:break-all}",
      ".vt-test-result.is-ok{background:#f0fdf4;color:#15803d}",
      ".vt-test-result.is-error{background:#fef2f2;color:#b91c1c}",
      ".vt-fab{appearance:none;position:fixed;right:22px;bottom:22px;z-index:1;display:inline-flex;align-items:center;gap:8px;height:42px;padding:0 15px 0 8px;border-radius:999px;border:1px solid rgba(255,255,255,.14);background:#0b1220;color:#f8fafc;font-family:inherit;font-size:13px;font-weight:600;letter-spacing:.01em;cursor:pointer;box-shadow:0 12px 30px rgba(2,6,23,.3),0 2px 6px rgba(2,6,23,.2),inset 0 1px 0 rgba(255,255,255,.08);transition:transform .15s ease,box-shadow .15s ease,background .15s ease}",
      ".vt-fab:hover{background:#111827;transform:translateY(-1px);box-shadow:0 16px 36px rgba(2,6,23,.34),0 3px 8px rgba(2,6,23,.2)}",
      ".vt-fab:active{transform:translateY(0)}",
      ".vt-fab:focus-visible{outline:2px solid #86efac;outline-offset:2px}",
      ".vt-fab-badge{width:26px;height:26px;flex:none;border-radius:50%;display:grid;place-items:center;color:#052e16;background:linear-gradient(135deg,#4ade80,#16a34a);box-shadow:inset 0 1px 1px rgba(255,255,255,.4)}",
      ".vt-fab-badge svg{width:12px;height:12px;margin-left:1px}",
      ".vt-fab-text{white-space:nowrap}",
      "</style>",
      '<div class="vt-root">',
      '  <div class="vt-panel" role="dialog" aria-label="VoyanTest UI 自动化" hidden>',
      '    <div class="vt-head">',
      '      <div class="vt-head-brand">',
      '        <div class="vt-mark">' + ICONS.mark + "</div>",
      '        <div><div class="vt-eyebrow">HiFox × VoyanTest</div><div class="vt-title">UI 自动化工作台</div></div>',
      "      </div>",
      '      <div class="vt-head-actions">',
      '        <button type="button" class="vt-icon-btn" data-act="settings" title="后端设置" aria-label="后端设置">' + ICONS.gear + "</button>",
      '        <button type="button" class="vt-icon-btn" data-act="close-panel" title="收起" aria-label="收起">' + ICONS.close + "</button>",
      "      </div>",
      "    </div>",
      '    <div class="vt-main" data-view="main">',
      '      <button type="button" class="vt-item vt-item--record" data-module="recordings">',
      '        <span class="vt-item-icon">' + ICONS.record + "</span>",
      '        <span class="vt-item-text"><span class="vt-item-title">录制回放</span><span class="vt-item-desc">录制浏览器操作，生成可回放用例</span></span>',
      '        <span class="vt-item-arrow">' + ICONS.arrow + "</span>",
      "      </button>",
      '      <button type="button" class="vt-item vt-item--cases" data-module="cases">',
      '        <span class="vt-item-icon">' + ICONS.cases + "</span>",
      '        <span class="vt-item-text"><span class="vt-item-title">UI 用例</span><span class="vt-item-desc">管理 UI 用例、套件与元素</span></span>',
      '        <span class="vt-item-arrow">' + ICONS.arrow + "</span>",
      "      </button>",
      '      <button type="button" class="vt-item vt-item--run" data-module="execution">',
      '        <span class="vt-item-icon">' + ICONS.run + "</span>",
      '        <span class="vt-item-text"><span class="vt-item-title">执行中心</span><span class="vt-item-desc">批量执行、实时进度与停止控制</span></span>',
      '        <span class="vt-item-arrow">' + ICONS.arrow + "</span>",
      "      </button>",
      '      <button type="button" class="vt-item vt-item--report" data-module="reports">',
      '        <span class="vt-item-icon">' + ICONS.report + "</span>",
      '        <span class="vt-item-text"><span class="vt-item-title">执行报告</span><span class="vt-item-desc">查看步骤、截图、断言与失败分类</span></span>',
      '        <span class="vt-item-arrow">' + ICONS.arrow + "</span>",
      "      </button>",
      '      <div class="vt-status-row">',
      '        <span class="vt-dot" data-status-dot></span>',
      '        <span class="vt-status-text" data-status-text>正在检测后端…</span>',
      '        <button type="button" class="vt-status-link" data-act="refresh">检测</button>',
      "      </div>",
      "    </div>",
      '    <div class="vt-settings" data-view="settings" hidden>',
      '      <div class="vt-settings-head"><button type="button" class="vt-back" data-act="back">' + ICONS.back + "返回</button><span class=\"vt-settings-title\">后端设置</span></div>",
      '      <label class="vt-label" for="vt-url-input">VoyanTest 服务地址</label>',
      '      <input id="vt-url-input" class="vt-input" data-url-input type="url" placeholder="http://127.0.0.1:8002" spellcheck="false" autocomplete="off">',
      '      <div class="vt-hint">默认 http://127.0.0.1:8002，修改后保存到本地配置；覆盖层将使用该地址加载 VoyanTest。</div>',
      '      <div class="vt-actions">',
      '        <button type="button" class="vt-btn vt-btn--ghost" data-act="test-url">测试连接</button>',
      '        <button type="button" class="vt-btn vt-btn--primary" data-act="save-url">保存</button>',
      "      </div>",
      '      <div class="vt-test-result" data-test-result hidden></div>',
      "    </div>",
      '    <div class="vt-foot"><span><b>VoyanTest</b> 嵌入式 UI 自动化</span><span>Ctrl+Shift+U 关闭覆盖层</span></div>',
      "  </div>",
      '  <button type="button" class="vt-fab" aria-haspopup="dialog" aria-expanded="false" title="打开 VoyanTest UI 自动化">',
      '    <span class="vt-fab-badge">' + ICONS.mark + "</span>",
      '    <span class="vt-fab-text">UI 自动化</span>',
      "  </button>",
      "</div>",
    ].join("\n");

    document.body.appendChild(host);

    var root = shadow.querySelector(".vt-root");
    var panel = shadow.querySelector(".vt-panel");
    var fab = shadow.querySelector(".vt-fab");
    var mainView = shadow.querySelector('[data-view="main"]');
    var settingsView = shadow.querySelector('[data-view="settings"]');
    var statusDot = shadow.querySelector("[data-status-dot]");
    var statusText = shadow.querySelector("[data-status-text]");
    var urlInput = shadow.querySelector("[data-url-input]");
    var testResult = shadow.querySelector("[data-test-result]");
    var foot = shadow.querySelector(".vt-foot");

    // Keep page-level shortcuts (HiFox command palette, chat, etc.) from
    // reacting to interactions inside the launcher.
    ["pointerdown", "mousedown", "mouseup", "click", "keydown", "keyup", "input"].forEach(function (type) {
      host.addEventListener(type, function (event) {
        event.stopPropagation();
      });
    });

    function setStatus(online, detail) {
      state.online = online;
      state.statusDetail = detail || "";
      statusDot.classList.remove("is-online", "is-offline", "is-checking");
      if (online === true) {
        statusDot.classList.add("is-online");
        statusText.textContent = "已连接 · " + state.url;
      } else if (online === false) {
        statusDot.classList.add("is-offline");
        statusText.textContent = "未连接 · " + state.url;
      } else {
        statusDot.classList.add("is-checking");
        statusText.textContent = "正在检测后端…";
      }
      statusText.title = detail || state.url;
    }

    function refreshStatus() {
      setStatus(null);
      return ipc
        .invoke("voyantest:test", { url: state.url })
        .then(function (res) {
          if (!panel || !state.open) return;
          if (res && res.ok) {
            setStatus(true, "HTTP " + res.status + " · " + state.url);
          } else {
            setStatus(false, (res && res.error) || "连接失败");
          }
        })
        .catch(function (err) {
          if (panel && state.open) setStatus(false, String((err && err.message) || err));
        });
    }

    function loadConfig() {
      return ipc
        .invoke("voyantest:config")
        .then(function (cfg) {
          if (cfg && cfg.baseUrl) {
            state.url = cfg.baseUrl;
            urlInput.value = state.url;
          }
        })
        .catch(function () {
          /* keep default */
        });
    }

    function openPanel() {
      state.open = true;
      state.view = "main";
      mainView.hidden = false;
      settingsView.hidden = true;
      foot.hidden = false;
      panel.hidden = false;
      fab.setAttribute("aria-expanded", "true");
      if (!state.opened) {
        state.opened = true;
        loadConfig().then(refreshStatus);
      } else {
        refreshStatus();
      }
    }

    function closePanel() {
      state.open = false;
      panel.hidden = true;
      fab.setAttribute("aria-expanded", "false");
    }

    function togglePanel() {
      if (state.open) closePanel();
      else openPanel();
    }

    function showSettings() {
      state.view = "settings";
      mainView.hidden = true;
      settingsView.hidden = false;
      foot.hidden = true;
      urlInput.value = state.url;
      testResult.hidden = true;
      testResult.className = "vt-test-result";
      setTimeout(function () {
        try {
          urlInput.focus();
          urlInput.select();
        } catch (e) {
          /* ignore */
        }
      }, 0);
    }

    function showMain() {
      state.view = "main";
      settingsView.hidden = true;
      mainView.hidden = false;
      foot.hidden = false;
      refreshStatus();
    }

    function setTestResult(kind, text) {
      testResult.hidden = false;
      testResult.className = "vt-test-result" + (kind ? " is-" + kind : "");
      testResult.textContent = text;
    }

    function openModule(module) {
      closePanel();
      ipc
        .invoke("voyantest:open", { path: module })
        .then(function (res) {
          if (!res || !res.ok) {
            openPanel();
            setStatus(false, (res && res.error) || "打开失败");
          }
        })
        .catch(function (err) {
          openPanel();
          setStatus(false, String((err && err.message) || err));
        });
    }

    fab.addEventListener("click", function (event) {
      event.preventDefault();
      togglePanel();
    });

    panel.addEventListener("click", function (event) {
      var target = event.target && event.target.closest ? event.target.closest("[data-act],[data-module]") : null;
      if (!target) return;
      event.preventDefault();
      var module = target.getAttribute("data-module");
      if (module) {
        openModule(module);
        return;
      }
      var act = target.getAttribute("data-act");
      if (act === "close-panel") closePanel();
      else if (act === "settings") showSettings();
      else if (act === "back") showMain();
      else if (act === "refresh") refreshStatus();
      else if (act === "test-url") {
        if (state.testing) return;
        state.testing = true;
        var candidate = String(urlInput.value || "").trim();
        setTestResult("", "正在测试 " + (candidate || "…"));
        ipc
          .invoke("voyantest:test", { url: candidate })
          .then(function (res) {
            if (res && res.ok) setTestResult("ok", "连接成功 · HTTP " + res.status + " · " + res.url);
            else setTestResult("error", "连接失败：" + ((res && res.error) || "未知错误"));
          })
          .catch(function (err) {
            setTestResult("error", "连接失败：" + String((err && err.message) || err));
          })
          .then(function () {
            state.testing = false;
          });
      } else if (act === "save-url") {
        var next = String(urlInput.value || "").trim();
        ipc
          .invoke("voyantest:set-url", { url: next })
          .then(function (res) {
            if (res && res.ok) {
              state.url = res.baseUrl;
              urlInput.value = res.baseUrl;
              setTestResult("ok", "已保存：" + res.baseUrl);
              setStatus(null);
              refreshStatus();
            } else {
              setTestResult("error", (res && res.error) || "保存失败");
            }
          })
          .catch(function (err) {
            setTestResult("error", "保存失败：" + String((err && err.message) || err));
          });
      }
    });

    urlInput.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        var btn = shadow.querySelector('[data-act="save-url"]');
        if (btn) btn.click();
      }
    });

    document.addEventListener(
      "pointerdown",
      function (event) {
        if (!state.open) return;
        var path = typeof event.composedPath === "function" ? event.composedPath() : [];
        if (path.indexOf(host) !== -1) return;
        closePanel();
      },
      true
    );

    document.addEventListener(
      "keydown",
      function (event) {
        if (event.key === "Escape" && state.open) {
          closePanel();
        }
      },
      true
    );

    // React to the window growing past the tray-popover threshold.
    window.addEventListener("resize", function () {
      if (state.open && (window.innerWidth < 700 || window.innerHeight < 420)) closePanel();
    });

    // Initial config load so the settings view is populated before first open.
    loadConfig();
    setStatus(null);
  }

  function boot() {
    try {
      if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", mount, { once: true });
      } else {
        mount();
      }
    } catch (e) {
      /* never break HiFox */
    }
  }

  boot();
})();
