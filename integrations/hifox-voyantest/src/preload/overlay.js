/* VoyanTest overlay preload: adds a "return to HiFox" pill on top of the
 * embedded VoyanTest page. Loaded only for the WebContentsView created by
 * main/voyantest.js.
 */
;(function () {
  "use strict";

  var HOST_ID = "vt-hifox-return";

  function mount() {
    if (!document.body || document.getElementById(HOST_ID)) return;
    var ipc;
    try {
      ipc = require("electron").ipcRenderer;
    } catch (e) {
      return;
    }
    if (!ipc) return;

    var host = document.createElement("div");
    host.id = HOST_ID;
    host.setAttribute("data-voyantest", "overlay");
    var shadow = host.attachShadow({ mode: "open" });
    shadow.innerHTML = [
      "<style>",
      ":host{all:initial}",
      ".vt-return{position:fixed;right:18px;bottom:18px;z-index:2147483647;display:inline-flex;align-items:center;gap:7px;height:40px;padding:0 14px 0 8px;border-radius:999px;border:1px solid rgba(255,255,255,.16);background:rgba(11,18,32,.92);color:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans SC','PingFang SC','Microsoft YaHei',sans-serif;font-size:12.5px;font-weight:600;letter-spacing:.01em;cursor:pointer;box-shadow:0 12px 30px rgba(2,6,23,.32),inset 0 1px 0 rgba(255,255,255,.08);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);transition:transform .15s ease,background .15s ease}",
      ".vt-return:hover{background:#111827;transform:translateY(-1px)}",
      ".vt-return:active{transform:translateY(0)}",
      ".vt-return:focus-visible{outline:2px solid #86efac;outline-offset:2px}",
      ".vt-badge{width:24px;height:24px;border-radius:50%;flex:none;display:grid;place-items:center;color:#052e16;background:linear-gradient(135deg,#4ade80,#16a34a);box-shadow:inset 0 1px 1px rgba(255,255,255,.4)}",
      ".vt-badge svg{width:11px;height:11px;margin-left:1px}",
      ".vt-back{display:inline-flex;align-items:center;gap:4px;white-space:nowrap}",
      ".vt-back svg{width:12px;height:12px}",
      "</style>",
      '<button type="button" class="vt-return" title="VoyanTest · 返回 HiFox 主界面（Ctrl+Shift+U）">',
      '  <span class="vt-badge"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.2v13.6a1 1 0 0 0 1.52.85l10.2-6.8a1 1 0 0 0 0-1.7L9.52 4.35A1 1 0 0 0 8 5.2Z" fill="currentColor"/></svg></span>',
      '  <span class="vt-back"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>返回 HiFox</span>',
      "</button>",
    ].join("\n");

    shadow.querySelector(".vt-return").addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      ipc.invoke("voyantest:close").catch(function () {});
    });
    ["pointerdown", "mousedown", "mouseup", "click"].forEach(function (type) {
      host.addEventListener(type, function (event) {
        event.stopPropagation();
      });
    });

    window.addEventListener(
      "keydown",
      function (event) {
        if (event.ctrlKey && event.shiftKey && String(event.key).toLowerCase() === "u") {
          event.preventDefault();
          event.stopPropagation();
          ipc.invoke("voyantest:close").catch(function () {});
        }
      },
      true
    );

    document.body.appendChild(host);
  }

  try {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", mount, { once: true });
    } else {
      mount();
    }
  } catch (e) {
    /* never break the page */
  }
})();
