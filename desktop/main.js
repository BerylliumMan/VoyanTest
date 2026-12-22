'use strict';

/**
 * VoyanTest 桌面客户端（Electron 主进程）
 *
 * 设计（095 桌面客户端中心）：
 *   - 所有业务能力在客户端：Electron 内嵌「本地引擎」（现有 FastAPI 应用，仅监听 127.0.0.1），
 *     页面/录制/接口与 UI 执行/AI 生成/报告渲染/调度都在客户端进程内完成。
 *   - 服务端只做数据存储：客户端仅通过 PostgreSQL 协议连接远端存储（默认 127.0.0.1:15435/uitest），
 *     不再访问任何服务端 Web 页面/HTTP API，也不依赖服务端 worker。
 *   - 启动前先在「连接存储服务」窗口测试并保存存储地址；配置保存在客户端 userData/config.json。
 */

const { app, BrowserWindow, Menu, ipcMain, dialog, shell } = require('electron');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const net = require('node:net');
const crypto = require('node:crypto');
const { spawn } = require('node:child_process');
const { Client } = require('pg');

const APP_NAME = 'VoyanTest';
app.setName(APP_NAME);

// userData 可在启动前由环境变量覆盖（测试/多实例隔离）
const APP_DATA_DIR = (() => {
  let base;
  try {
    base = app.getPath('appData');
  } catch {
    base = path.join(os.homedir(), '.config');
  }
  return process.env.VOYANTEST_USER_DATA || path.join(base, 'VoyanTest');
})();
app.setPath('userData', APP_DATA_DIR);

const CONFIG_FILE = path.join(APP_DATA_DIR, 'config.json');
const LOG_DIR = path.join(APP_DATA_DIR, 'logs');
const ENGINE_LOG = path.join(LOG_DIR, 'engine.log');
const BUNDLED_ENGINE = (() => {
  try {
    return path.join(process.resourcesPath, 'engine');
  } catch {
    return '';
  }
})();
const ENGINE_ROOT = process.env.VOYANTEST_ENGINE_ROOT
  || (BUNDLED_ENGINE && fs.existsSync(path.join(BUNDLED_ENGINE, 'app', 'main.py')) ? BUNDLED_ENGINE : path.resolve(__dirname, '..'));
const FRONTEND_DIST = path.join(ENGINE_ROOT, 'frontend', 'dist');
const ICON_PATH = path.join(__dirname, 'assets', 'icon.png');

let engineProc = null;
let enginePort = null;
let engineStopping = false;
let quitting = false;
let mainWindow = null;
let setupWindow = null;
let splashWindow = null;
let booting = false;
let pendingBoot = false;
const engineTail = [];

function tailPush(line) {
  const clean = String(line || '').replace(/\s+$/, '');
  if (!clean) return;
  engineTail.push(clean);
  if (engineTail.length > 80) engineTail.shift();
}

function defaultStorage() {
  return {
    host: process.env.VOYANTEST_STORAGE_HOST || '127.0.0.1',
    port: Number(process.env.VOYANTEST_STORAGE_PORT || 15435),
    database: process.env.VOYANTEST_STORAGE_DB || 'uitest',
    user: process.env.VOYANTEST_STORAGE_USER || 'postgres',
    password: process.env.VOYANTEST_STORAGE_PASSWORD || '',
  };
}

function defaultConfig() {
  return {
    version: 1,
    storage: defaultStorage(),
    sessionSecret: crypto.randomBytes(32).toString('hex'),
  };
}

function loadConfig() {
  try {
    if (!fs.existsSync(CONFIG_FILE)) return null;
    const cfg = JSON.parse(fs.readFileSync(CONFIG_FILE, 'utf8'));
    if (!cfg || !cfg.storage || !cfg.storage.host || !cfg.storage.database || !cfg.storage.user) return null;
    if (!cfg.sessionSecret) cfg.sessionSecret = crypto.randomBytes(32).toString('hex');
    return cfg;
  } catch (err) {
    tailPush(`读取客户端配置失败: ${err.message}`);
    return null;
  }
}

function saveConfig(cfg) {
  fs.mkdirSync(APP_DATA_DIR, { recursive: true });
  fs.writeFileSync(CONFIG_FILE, JSON.stringify(cfg, null, 2), { mode: 0o600 });
  try {
    fs.chmodSync(CONFIG_FILE, 0o600);
  } catch {
    /* ignore */
  }
}

function normalizeStorage(input) {
  const s = input && typeof input === 'object' ? input : {};
  const port = Number(s.port);
  return {
    host: String(s.host || '').trim(),
    port: Number.isInteger(port) && port > 0 && port < 65536 ? port : 5432,
    database: String(s.database || '').trim(),
    user: String(s.user || '').trim(),
    password: String(s.password == null ? '' : s.password),
    ssl: Boolean(s.ssl),
  };
}

function validateStorage(s) {
  if (!s.host) return '请填写存储服务器地址';
  if (!s.port) return '存储端口不合法';
  if (!s.database) return '请填写数据库名';
  if (!s.user) return '请填写数据库用户名';
  return '';
}

function databaseUrl(s) {
  const user = encodeURIComponent(s.user);
  const pass = encodeURIComponent(s.password || '');
  const auth = s.password ? `${user}:${pass}` : user;
  const query = s.ssl ? '?ssl=require' : '';
  return `postgresql+asyncpg://${auth}@${s.host}:${s.port}/${encodeURIComponent(s.database)}${query}`;
}

function pgClient(s) {
  return new Client({
    host: s.host,
    port: s.port,
    database: s.database,
    user: s.user,
    password: s.password || undefined,
    ssl: s.ssl ? { rejectUnauthorized: false } : false,
    connectionTimeoutMillis: 6000,
    statement_timeout: 6000,
  });
}

async function testStorage(input) {
  const s = normalizeStorage(input);
  const msg = validateStorage(s);
  if (msg) return { ok: false, error: msg };
  let client;
  try {
    client = pgClient(s);
    await client.connect();
    const r = await client.query(
      "select current_database() as db, current_user as usr, (select count(*) from information_schema.tables where table_schema='public') as tables",
    );
    const row = r.rows && r.rows[0];
    return { ok: true, info: { database: row?.db || s.database, user: row?.usr || s.user, tables: Number(row?.tables || 0) } };
  } catch (err) {
    return { ok: false, error: humanDbError(err, s) };
  } finally {
    try {
      if (client) await client.end();
    } catch {
      /* ignore */
    }
  }
}

function humanDbError(err, s) {
  const code = err && err.code;
  if (code === 'ECONNREFUSED') return `无法连接存储服务 ${s.host}:${s.port}（连接被拒绝，请确认服务端 PostgreSQL 已启动）`;
  if (code === 'ETIMEDOUT' || code === 'ENOTFOUND' || code === 'EHOSTUNREACH') return `无法连接存储服务 ${s.host}:${s.port}（${err.message}）`;
  if (code === '28P01' || code === '28000') return '存储认证失败：数据库用户名或密码不正确';
  if (code === '3D000') return `数据库 ${s.database} 不存在`;
  if (/timeout/i.test(String(err.message || ''))) return `连接存储服务超时（${s.host}:${s.port}）`;
  return err && err.message ? String(err.message) : '连接存储服务失败';
}

function getPython() {
  if (process.env.VOYANTEST_PYTHON) return process.env.VOYANTEST_PYTHON;
  for (const candidate of [path.join(ENGINE_ROOT, 'venv', 'bin', 'python'), path.join(ENGINE_ROOT, 'venv', 'bin', 'python3')]) {
    if (fs.existsSync(candidate)) return candidate;
  }
  return 'python3';
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function engineURL(port) {
  return `http://127.0.0.1:${port}`;
}

function sendSplashStatus(text) {
  if (!splashWindow || splashWindow.isDestroyed()) return;
  splashWindow.webContents.executeJavaScript(`window.setSplashStatus && window.setSplashStatus(${JSON.stringify(text)})`).catch(() => {});
}

function createSplash() {
  if (splashWindow && !splashWindow.isDestroyed()) return splashWindow;
  splashWindow = new BrowserWindow({
    width: 540,
    height: 360,
    frame: false,
    resizable: false,
    movable: true,
    minimizable: false,
    maximizable: false,
    show: true,
    center: true,
    backgroundColor: '#0b1220',
    icon: ICON_PATH,
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  splashWindow.loadFile(path.join(__dirname, 'splash.html'));
  splashWindow.on('closed', () => {
    splashWindow = null;
  });
  return splashWindow;
}

function closeSplash() {
  if (splashWindow && !splashWindow.isDestroyed()) splashWindow.close();
  splashWindow = null;
}

function openExternal(url) {
  try {
    if (/^https?:\/\//i.test(url)) shell.openExternal(url);
  } catch {
    /* ignore */
  }
}

function createMainWindow(port) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.show();
    mainWindow.focus();
    mainWindow.loadURL(engineURL(port));
    return mainWindow;
  }
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1180,
    minHeight: 720,
    show: false,
    title: APP_NAME,
    icon: ICON_PATH,
    backgroundColor: '#0b1220',
    autoHideMenuBar: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
    },
  });
  mainWindow.once('ready-to-show', () => {
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.show();
  });
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith(engineURL(port))) return { action: 'allow' };
    openExternal(url);
    return { action: 'deny' };
  });
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (url.startsWith(engineURL(port)) || url.startsWith('http://127.0.0.1:') || url.startsWith('http://localhost:')) return;
    event.preventDefault();
    openExternal(url);
  });
  mainWindow.webContents.on('render-process-gone', (_event, details) => {
    tailPush(`渲染进程退出: ${details.reason || 'unknown'}`);
    if (!quitting) {
      dialog.showMessageBox(mainWindow, {
        type: 'warning',
        title: 'VoyanTest',
        message: '界面进程意外退出',
        detail: `原因：${details.reason || 'unknown'}。可重新加载窗口。`,
        buttons: ['重新加载', '退出'],
        defaultId: 0,
        cancelId: 1,
      }).then(({ response }) => {
        if (response === 0 && mainWindow && !mainWindow.isDestroyed()) mainWindow.reload();
        else app.quit();
      }).catch(() => {});
    }
  });
  mainWindow.on('closed', () => {
    mainWindow = null;
  });
  mainWindow.loadURL(engineURL(port));
  return mainWindow;
}

function openSetupWindow(initialError) {
  if (setupWindow && !setupWindow.isDestroyed()) {
    setupWindow.show();
    setupWindow.focus();
    if (initialError) {
      setupWindow.webContents.executeJavaScript(`window.setSetupError && window.setSetupError(${JSON.stringify(String(initialError))})`).catch(() => {});
    }
    return setupWindow;
  }
  setupWindow = new BrowserWindow({
    width: 780,
    height: 690,
    resizable: false,
    maximizable: false,
    fullscreenable: false,
    title: '连接存储服务 · VoyanTest',
    icon: ICON_PATH,
    backgroundColor: '#0b1220',
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload-setup.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  });
  setupWindow.loadFile(path.join(__dirname, 'setup.html'));
  setupWindow.once('ready-to-show', () => setupWindow && setupWindow.show());
  setupWindow.on('closed', () => {
    setupWindow = null;
    if (!mainWindow && !booting && !pendingBoot && !quitting) app.quit();
  });
  if (initialError) {
    setupWindow.webContents.once('did-finish-load', () => {
      setupWindow.webContents.executeJavaScript(`window.setSetupError && window.setSetupError(${JSON.stringify(String(initialError))})`).catch(() => {});
    });
  }
  return setupWindow;
}

function stopEngine() {
  engineStopping = true;
  const proc = engineProc;
  engineProc = null;
  enginePort = null;
  if (!proc || proc.exitCode !== null) return Promise.resolve();
  return new Promise((resolve) => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      resolve();
    };
    const timer = setTimeout(() => {
      try {
        proc.kill('SIGKILL');
      } catch {
        /* ignore */
      }
      finish();
    }, 4000);
    proc.once('exit', () => {
      clearTimeout(timer);
      finish();
    });
    try {
      proc.kill('SIGTERM');
    } catch {
      clearTimeout(timer);
      finish();
    }
  });
}

async function startEngine(cfg) {
  await stopEngine();
  engineStopping = false;
  engineTail.length = 0;
  fs.mkdirSync(LOG_DIR, { recursive: true });
  const port = await getFreePort();
  const py = getPython();
  const env = {
    ...process.env,
    DATABASE_URL: databaseUrl(cfg.storage),
    APP_HOST: '127.0.0.1',
    APP_PORT: String(port),
    APP_WORKERS: '1',
    QUEUE_ENABLED: 'false',
    QUEUE_CONSUMER_ENABLED: 'false',
    DISABLE_CREATE_ALL: 'false',
    SESSION_SECRET_KEY: cfg.sessionSecret,
    TZ: 'Asia/Shanghai',
    PYTHONUNBUFFERED: '1',
    VOYANTEST_STATIC_DIR: fs.existsSync(path.join(FRONTEND_DIST, 'index.html')) ? FRONTEND_DIST : path.join(ENGINE_ROOT, 'app', 'static'),
    VOYANTEST_DESKTOP: '1',
  };
  // 防止外部 shell 的 CORS/Cookie 相关值干扰客户端同源加载
  delete env.CORS_ALLOW_ORIGINS;

  const out = fs.openSync(ENGINE_LOG, 'a');
  fs.writeSync(out, `\n=== ${new Date().toISOString()} 启动本地引擎 port=${port} db=${cfg.storage.host}:${cfg.storage.port}/${cfg.storage.database} ===\n`);

  const proc = spawn(
    py,
    ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(port), '--workers', '1', '--log-level', 'warning'],
    { cwd: ENGINE_ROOT, env, stdio: ['ignore', out, out] },
  );
  engineProc = proc;
  enginePort = port;
  fs.closeSync(out);
  proc.on('error', (err) => tailPush(`本地引擎进程错误: ${err.message}`));
  proc.on('exit', (code, signal) => {
    tailPush(`本地引擎退出 code=${code} signal=${signal || ''}`);
    if (engineProc === proc) engineProc = null;
  });

  sendSplashStatus('正在启动本地引擎…');
  const deadline = Date.now() + 120000;
  let lastErr = '';
  while (Date.now() < deadline) {
    if (proc.exitCode !== null) {
      throw new Error(`本地引擎提前退出（code=${proc.exitCode}）。请检查存储连接或查看日志：${ENGINE_LOG}`);
    }
    try {
      const res = await fetch(`${engineURL(port)}/health`, { signal: AbortSignal.timeout(2500) });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.status === 'ok' && data.database === 'ok') {
        sendSplashStatus('本地引擎已就绪，正在载入工作台…');
        return port;
      }
      if (res.ok && data.database && data.database !== 'ok') lastErr = `存储连接异常：${data.database}`;
    } catch (err) {
      lastErr = err && err.message ? err.message : String(err);
    }
    await sleep(450);
  }
  throw new Error(`本地引擎启动超时${lastErr ? `：${lastErr}` : ''}。日志：${ENGINE_LOG}`);
}

async function bootApp() {
  if (booting) return;
  booting = true;
  try {
    const cfg = loadConfig();
    if (!cfg) {
      booting = false;
      openSetupWindow();
      return;
    }
    await stopEngine();
    createSplash();
    sendSplashStatus('正在连接存储服务…');
    const port = await startEngine(cfg);
    closeSplash();
    createMainWindow(port);
  } catch (err) {
    closeSplash();
    const detail = [String(err && err.message ? err.message : err), '', '最近引擎日志：', ...engineTail.slice(-12)].join('\n');
    tailPush(`启动失败: ${detail}`);
    const { response } = await dialog.showMessageBox({
      type: 'error',
      title: 'VoyanTest 启动失败',
      message: '无法启动客户端或连接数据存储',
      detail: detail.slice(0, 1800),
      buttons: ['存储连接设置…', '打开引擎日志', '退出'],
      defaultId: 0,
      cancelId: 2,
    });
    if (response === 0) {
      openSetupWindow('连接存储服务失败，请检查地址、端口、数据库与凭据。');
    } else if (response === 1) {
      shell.openPath(ENGINE_LOG);
      openSetupWindow('连接存储服务失败，请检查后重试。');
    } else {
      app.quit();
    }
  } finally {
    booting = false;
  }
}

function buildMenu() {
  const isMac = process.platform === 'darwin';
  const template = [
    ...(isMac
      ? [{
          label: APP_NAME,
          submenu: [
            { role: 'about', label: '关于 VoyanTest' },
            { type: 'separator' },
            { label: '存储连接设置…', click: () => openSetupWindow() },
            { type: 'separator' },
            { role: 'quit', label: '退出 VoyanTest' },
          ],
        }]
      : [{
          label: APP_NAME,
          submenu: [
            {
              label: '关于 VoyanTest',
              click: () => {
                dialog.showMessageBox({
                  type: 'info',
                  title: '关于 VoyanTest',
                  message: `VoyanTest 桌面客户端 ${app.getVersion()}`,
                  detail: `本地引擎：${ENGINE_ROOT}\n存储服务：仅 PostgreSQL 数据存储\n配置文件：${CONFIG_FILE}\nElectron ${process.versions.electron} · Chromium ${process.versions.chrome} · Node ${process.versions.node}`,
                  buttons: ['确定'],
                }).catch(() => {});
              },
            },
            { type: 'separator' },
            { label: '存储连接设置…', click: () => openSetupWindow() },
            { label: '打开客户端配置目录', click: () => shell.openPath(APP_DATA_DIR) },
            { label: '查看引擎日志', click: () => shell.openPath(ENGINE_LOG) },
            { type: 'separator' },
            { role: 'quit', label: '退出 VoyanTest' },
          ],
        }]),
    {
      label: '编辑',
      submenu: [
        { role: 'undo', label: '撤销' },
        { role: 'redo', label: '重做' },
        { type: 'separator' },
        { role: 'cut', label: '剪切' },
        { role: 'copy', label: '复制' },
        { role: 'paste', label: '粘贴' },
        { role: 'selectAll', label: '全选' },
      ],
    },
    {
      label: '视图',
      submenu: [
        { role: 'reload', label: '重新加载' },
        { role: 'forceReload', label: '强制重新加载' },
        { role: 'toggleDevTools', label: '开发者工具' },
        { type: 'separator' },
        { role: 'resetZoom', label: '实际大小' },
        { role: 'zoomIn', label: '放大' },
        { role: 'zoomOut', label: '缩小' },
        { type: 'separator' },
        { role: 'togglefullscreen', label: '切换全屏' },
      ],
    },
    {
      label: '窗口',
      submenu: [
        { role: 'minimize', label: '最小化' },
        { role: 'close', label: '关闭' },
      ],
    },
    {
      label: '帮助',
      submenu: [
        {
          label: '架构说明：客户端中心 / 服务端只存数据',
          click: () => {
            dialog.showMessageBox({
              type: 'info',
              title: 'VoyanTest 桌面架构',
              message: '客户端完成全部操作，服务端只做数据存储',
              detail: '· 界面、登录、用例管理、录制回放、接口/UI 执行、AI 生成、报告与调度均在本机客户端进程内运行。\n· 本地引擎只监听 127.0.0.1，不对外提供 Web 服务。\n· 远端只保留 PostgreSQL 作为数据存储（当前项目配置指向它的连接地址）。\n· 报告截图等运行产物保存在客户端本机。',
              buttons: ['知道了'],
            }).catch(() => {});
          },
        },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

// ---------- IPC ----------
ipcMain.handle('setup:init-state', () => {
  const cfg = loadConfig();
  return {
    storage: cfg ? cfg.storage : defaultStorage(),
    hasExistingConfig: Boolean(cfg),
    appVersion: app.getVersion(),
    defaultStorage: defaultStorage(),
    engineRoot: ENGINE_ROOT,
  };
});

ipcMain.handle('setup:test', async (_event, input) => testStorage(input));

ipcMain.handle('setup:connect', async (_event, input) => {
  const s = normalizeStorage(input);
  const result = await testStorage(s);
  if (!result.ok) return result;
  const cfg = loadConfig() || defaultConfig();
  cfg.storage = s;
  if (!cfg.sessionSecret) cfg.sessionSecret = crypto.randomBytes(32).toString('hex');
  saveConfig(cfg);
  // 先创建启动画面，避免关闭设置窗口后触发 window-all-closed 提前退出
  pendingBoot = true;
  createSplash();
  sendSplashStatus('存储连接成功，正在启动本地引擎…');
  if (setupWindow && !setupWindow.isDestroyed()) {
    setupWindow.close();
  }
  setTimeout(() => {
    pendingBoot = false;
    bootApp();
  }, 80);
  return { ok: true, info: result.info };
});

ipcMain.handle('setup:quit', () => {
  quitting = true;
  app.quit();
});

// ---------- App lifecycle ----------
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    } else if (setupWindow && !setupWindow.isDestroyed()) {
      setupWindow.show();
      setupWindow.focus();
    }
  });

  app.whenReady().then(() => {
    fs.mkdirSync(LOG_DIR, { recursive: true });
    buildMenu();
    if (process.env.VOYANTEST_SETUP_ONLY === '1') {
      openSetupWindow();
    } else if (process.env.VOYANTEST_STORAGE_ONLY === '1') {
      // 仅测试存储连接，不启动引擎
      createSplash();
      showStorageProbe();
    } else {
      bootApp();
    }
    app.on('activate', () => {
      if (!mainWindow && !setupWindow) bootApp();
    });
  });

  app.on('window-all-closed', () => {
    if (pendingBoot || booting) return;
    if (process.platform !== 'darwin') app.quit();
  });

  app.on('before-quit', () => {
    quitting = true;
    stopEngine();
  });
}

async function showStorageProbe() {
  // 仅用于无窗口自动化检查存储连通性（不进入业务界面）
  const cfg = loadConfig() || defaultConfig();
  const res = await testStorage(cfg.storage);
  closeSplash();
  const win = new BrowserWindow({
    width: 620,
    height: 300,
    show: true,
    title: 'VoyanTest 存储自检',
    backgroundColor: '#0b1220',
    icon: ICON_PATH,
    webPreferences: { contextIsolation: true, nodeIntegration: false },
  });
  const payload = JSON.stringify({ ok: res.ok, error: res.error || '', info: res.info || null, storage: { ...cfg.storage, password: '***' } }, null, 2);
  const html = `<!doctype html><html><body style="margin:0;background:#0b1220;color:#e2e8f0;font:14px/1.6 system-ui;padding:28px"><h2 style="margin:0 0 12px;color:${res.ok ? '#34d399' : '#f87171'}">${res.ok ? '存储自检通过' : '存储自检失败'}</h2><pre style="white-space:pre-wrap">${payload.replace(/[<>&]/g, (c) => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;' }[c]))}</pre></body></html>`;
  win.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(html));
}
