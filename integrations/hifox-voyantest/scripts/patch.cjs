#!/usr/bin/env node
"use strict";

/**
 * Patch an extracted HiFox AppDir so it embeds VoyanTest:
 *   - resources/HiFox.asar/main/voyantest.js        (new main-process module)
 *   - resources/HiFox.asar/main/index.js           (loads the module after HiFox's main bundle)
 *   - resources/HiFox.asar/preload/voyantest-overlay.js (overlay preload)
 *   - resources/HiFox.asar/preload/index.js        (appended launcher UI)
 *
 * Usage:
 *   node scripts/patch.cjs --app-root /tmp/hifox-vt-build/AppDir --src .
 *
 * @electron/asar is resolved from NODE_PATH (or a local node_modules).
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

function fail(message) {
  console.error("[patch] " + message);
  process.exit(1);
}

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--app-root") out.appRoot = argv[++i];
    else if (arg === "--src") out.src = argv[++i];
    else if (arg === "--keep-temp") out.keepTemp = true;
    else if (arg === "--help") out.help = true;
    else fail("未知参数: " + arg);
  }
  return out;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (args.help) {
    console.log("用法: node scripts/patch.cjs --app-root <HiFox AppDir> --src <integration dir>");
    return;
  }
  const srcDir = path.resolve(args.src || path.join(__dirname, ".."));
  const appRoot = path.resolve(args.appRoot || "");
  if (!args.appRoot) fail("缺少 --app-root");
  const asarPath = path.join(appRoot, "resources", "HiFox.asar");
  if (!fs.existsSync(asarPath)) fail("未找到 " + asarPath + "（请确认 --app-root 指向解包后的 HiFox AppDir）");

  let asar;
  try {
    asar = require("@electron/asar");
  } catch (err) {
    fail("无法加载 @electron/asar，请先执行 npm install（或设置 NODE_PATH）: " + err.message);
  }

  const mainModule = path.join(srcDir, "src", "main", "voyantest.js");
  const overlayPreload = path.join(srcDir, "src", "preload", "overlay.js");
  const launcherPreload = path.join(srcDir, "src", "preload", "launcher.js");
  for (const file of [mainModule, overlayPreload, launcherPreload]) {
    if (!fs.existsSync(file)) fail("缺少源文件: " + file);
  }

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "hifox-asar-"));
  console.log("[patch] 解包 HiFox.asar -> " + tmp);
  try {
    asar.extractAll(asarPath, tmp);

    const mainDir = path.join(tmp, "main");
    const preloadDir = path.join(tmp, "preload");
    const indexJs = path.join(mainDir, "index.js");
    if (!fs.existsSync(indexJs)) fail("HiFox.asar 内未找到 main/index.js（HiFox 版本可能不兼容）");
    if (!fs.existsSync(path.join(mainDir, "index.jsc"))) {
      console.warn("[patch] 警告: 未找到 main/index.jsc；仍按通用包装方式注入");
    }

    // 1) main module
    fs.copyFileSync(mainModule, path.join(mainDir, "voyantest.js"));

    // 2) main/index.js: run HiFox's original bootstrap, then install our module.
    const originalIndex = fs.readFileSync(indexJs, "utf8");
    if (originalIndex.includes('require("./voyantest.js")')) {
      console.log("[patch] main/index.js 已包含 VoyanTest 注入，跳过");
    } else {
      const injected =
        originalIndex.replace(/\s*$/, "") +
        '\n\n/* VOYANTEST_INTEGRATION_BEGIN */\ntry {\n  require("./voyantest.js").install();\n} catch (err) {\n  console.error("[VoyanTest] install failed:", err && err.stack ? err.stack : err);\n}\n/* VOYANTEST_INTEGRATION_END */\n';
      fs.writeFileSync(indexJs, injected, "utf8");
      console.log("[patch] 已注入 main/index.js");
    }

    // 3) overlay preload
    fs.mkdirSync(preloadDir, { recursive: true });
    fs.copyFileSync(overlayPreload, path.join(preloadDir, "voyantest-overlay.js"));

    // 4) append launcher to HiFox main preload (idempotent).
    const preloadIndex = path.join(preloadDir, "index.js");
    if (!fs.existsSync(preloadIndex)) fail("HiFox.asar 内未找到 preload/index.js（HiFox 版本可能不兼容）");
    const launcherCode = fs.readFileSync(launcherPreload, "utf8");
    const preloadText = fs.readFileSync(preloadIndex, "utf8");
    if (preloadText.includes("VOYANTEST_LAUNCHER_BEGIN")) {
      console.log("[patch] preload/index.js 已包含 VoyanTest 启动器，跳过");
    } else {
      const appended =
        preloadText.replace(/\s*$/, "") +
        "\n\n/* VOYANTEST_LAUNCHER_BEGIN */\n" +
        launcherCode +
        "\n/* VOYANTEST_LAUNCHER_END */\n";
      fs.writeFileSync(preloadIndex, appended, "utf8");
      console.log("[patch] 已追加 preload/index.js 启动器");
    }

    // 5) Disable HiFox's own auto-update feed so an upstream update cannot
    // silently replace the patched AppImage/asar after we embed VoyanTest.
    const updateYml = path.join(appRoot, "resources", "app-update.yml");
    const disabledYml = updateYml + ".voyantest-disabled";
    if (fs.existsSync(updateYml)) {
      fs.renameSync(updateYml, disabledYml);
      console.log("[patch] 已禁用上游自动更新: resources/app-update.yml -> app-update.yml.voyantest-disabled");
    } else if (fs.existsSync(disabledYml)) {
      console.log("[patch] 上游自动更新已禁用（跳过）");
    } else {
      console.warn("[patch] 未找到 resources/app-update.yml，跳过自动更新禁用（版本可能不同）");
    }

    // 6) repack atomically at the destination path.
    const outPath = asarPath + ".new";
    if (fs.existsSync(outPath)) fs.rmSync(outPath, { force: true });
    console.log("[patch] 重新打包 HiFox.asar ...");
    await asar.createPackage(tmp, outPath);
    const stat = fs.statSync(outPath);
    if (!stat.size || stat.size < 100000) fail("重新打包后的 HiFox.asar 异常小: " + stat.size + " 字节");
    try {
      fs.renameSync(outPath, asarPath);
    } catch (err) {
      fs.rmSync(asarPath, { force: true });
      fs.renameSync(outPath, asarPath);
    }
    console.log("[patch] 完成: " + asarPath + " (" + (stat.size / 1024 / 1024).toFixed(2) + " MB)");
  } finally {
    if (!args.keepTemp) fs.rmSync(tmp, { recursive: true, force: true });
    else console.log("[patch] 保留临时目录: " + tmp);
  }
}

main().catch((err) => {
  console.error("[patch] 失败:", err && err.stack ? err.stack : err);
  process.exit(1);
});
