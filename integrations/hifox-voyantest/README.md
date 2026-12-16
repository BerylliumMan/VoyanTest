# HiFox × VoyanTest 集成（`integrations/hifox-voyantest`）

把 VoyanTest 的 UI 自动化能力嵌入 HiFox 0.4.595 桌面端：在 HiFox 主窗口内提供「录制回放 / UI 用例 / 执行中心 / 执行报告」四个工作区，并保留 HiFox 原有页面与交互。

- 上游：HiFox 0.4.595（Electron 43.5.1 / Chrome 150，Linux x64 AppImage）
- 集成版本：`0.4.595-voyantest.1`
- 交付物：`dist/HiFox-0.4.595-voyantest-x86_64.AppImage`（约 158 MB）
- 本目录是 VoyanTest 仓库的一部分，统一提交在 `master`；独立集成分支 `hifox-voyantest-integration`。

> 逆向过程、证据与风险见 [`docs/逆向分析与集成报告.md`](docs/逆向分析与集成报告.md)；
> 验收步骤/截图见 [`docs/验收记录.md`](docs/验收记录.md)；
> 面向使用者的说明见 [`VOYANTEST-README.md`](VOYANTEST-README.md)。

## 1. 它长什么样

| 主界面（右下角悬浮按钮） | 工作台面板 |
| --- | --- |
| ![主界面](docs/screenshots/01-hifox-main-with-fab.png) | ![面板](docs/screenshots/02-launcher-panel.png) |

| 后端设置 / 测试连接 | 覆盖层：录制回放 |
| --- | --- |
| ![设置](docs/screenshots/03-settings-test.png) | ![录制回放](docs/screenshots/04-overlay-recordings.png) |

| 后端不可用错误页 | 覆盖层：执行报告 |
| --- | --- |
| ![错误页](docs/screenshots/06-backend-unreachable.png) | ![执行报告](docs/screenshots/07-overlay-reports.png) |

## 2. 目录结构

```
integrations/hifox-voyantest/
├── README.md                      # 本文件（开发/构建/验证）
├── VOYANTEST-README.md            # 终端用户使用说明
├── package.json                   # 仅构建依赖：@electron/asar（版本锁定 4.3.4）
├── scripts/
│   ├── build_appimage.sh          # 复制上游 AppDir → patch → appimagetool 产出 AppImage
│   └── patch.cjs                  # 解包/修改/重打包 HiFox.asar（唯一入口）
├── src/
│   ├── main/voyantest.js          # 主进程：IPC、WebContentsView 覆盖层、配置、错误页
│   └── preload/
│       ├── launcher.js            # 注入 HiFox 页面的悬浮按钮与工作台面板（Shadow DOM）
│       └── overlay.js             # 注入 VoyanTest 页面的「返回 HiFox」胶囊
└── docs/
    ├── 逆向分析与集成报告.md
    ├── 验收记录.md
    └── screenshots/
```

## 3. 集成方式（为什么这样改）

对上游包的静态分析结论（详见报告）：

- `resources/app.asar` → `dist-entry/entry.js` 负责启动引导、`appres://` 协议和 `TASK_ENV_*` 环境，然后加载 `resources/HiFox.asar/main/index.js`。
- `HiFox.asar/main/index.js` 只有 89 字节，通过 `bytecode-loader.cjs` 加载 `index.jsc`（V8 字节码，3.07 MB）运行业务主进程；`preload/index.js` 向页面暴露 `__appHostBridge` 等桥接；主窗口加载远程 `https://app.hifox.com/login`。
- 业务逻辑在 V8 字节码里，直接反编译改业务成本高且脆弱；因此采用 **外层扩展（wrapper）**：不触碰 `index.jsc`，也不改远程站点，只在 `main` 和 `preload` 两个可读 JS 注入点追加代码。

注入点（`scripts/patch.cjs` 自动完成）：

1. 解包 `resources/HiFox.asar` 到临时目录。
2. 复制 `src/main/voyantest.js` → `main/voyantest.js`，并在 `main/index.js` 的 bytecode-loader 之后追加 `require("./voyantest.js").install();`。
3. 复制 `src/preload/overlay.js` → `preload/voyantest-overlay.js`，在 `preload/index.js` 末尾追加启动器代码（`launcher.js` 经 `fs.readFileSync` 内联，不依赖额外模块解析）。
4. 重新打包 `HiFox.asar` 回 `resources/`。
5. 将 `resources/app-update.yml` 重命名为 `app-update.yml.voyantest-disabled`，关闭上游自动更新。

`entry.js` 不改；`HiFox.asar/main/index.jsc` 不改；`app.asar` 不改。因此只需在每次上游升级时校验这三个文件并重跑 `patch.cjs`（版本适配点：`main/index.js` 的 loader 结构、`preload/index.js` 末尾、`entry.js` 的 `appres` 行为）。

### 主进程模块 `src/main/voyantest.js`

- 单例 `install()`（幂等）：注册 IPC + `app.whenReady` 预热配置；日志 `[VoyanTest/HiFox] VoyanTest 集成已加载（Electron 43.5.1）`。
- 覆盖层用 Electron 43 的 **`WebContentsView`**（旧 `BrowserView` 的替代）挂到 HiFox 主窗口的 `contentView`，动态切换显示/隐藏并同步 bounds（`resize`/`maximize`/`unmaximize`/`restore`/`enter-full-screen`/`leave-full-screen`），另留 120ms 定时器兜底同步。
- 首次打开覆盖层时解绑 `overlayView.webContents` 的 `windowOpenHandler` 并设 `setWindowOpenHandler(() => ({action:"deny"}))`，阻止在覆盖层里点链接时弹出新的真实浏览器窗口；`attachOverlay()` 首次 `loadURL`，之后同一路由复用当前页，切模块时再 `loadURL`。
- `loadURL()` 失败（如 `ERR_ABORTED`）不会导致主进程报错；真正加载失败（服务不可达）由 `did-fail-load` 触发本地错误页（`data:text/html`，含「VoyanTest 未连接」、失败 URL、错误码、`重试加载` 按钮），错误页仍可点右下角胶囊关闭。
- 配置：`VOYANTEST_URL` 环境变量 > `<userData>/voyantest.json` > 默认 `http://127.0.0.1:8002`。`normalizeBaseUrl` 只接受 `http(s)`，去掉 hash/query/尾斜杠；`probeServer` 用 Node `http/https` 2.5s 超时请求 `GET /health`，2xx–3xx 视为成功；设置改变时终止进行中的探测。

### 注入的 UI

**`launcher.js`（HiFox 页面）**

- 仅在 `*.hifox.com` 且窗口宽 ≥ 700px、鼠标不在覆盖层时渲染；`window.__VOYANTEST_TARGET__` 用于在覆盖层 open 时隐藏 HiFox 侧 FAB（避免与返回胶囊重叠）。
- Shadow DOM 隔离：`#vt-hifox-launcher` 容器固定在右下角；FAB 为 42px 高的绿色胶囊「UI 自动化」；面板 320px 宽，含状态点、四个模块卡片、后端设置页（输入地址、测试连接、保存、当前配置路径提示）、返回/关闭/收起。
- 通信：`window.voyantest` 由主进程 `webPreferences.preload` 注入（Electron 43 支持多 preload 数组），暴露 `getConfig/testServer/setUrl/open/close/state/onState`。`onState` 在覆盖层 open/close 时通知页面隐藏或恢复 FAB。
- 键盘：`Ctrl+Shift+U` 关闭覆盖层；`Escape` 仅关闭面板（不抢 HiFox 自己输入框的按键——除非面板/输入框聚焦）。
- 与页面事件隔离：按钮 `mousedown` 阻止冒泡并 `preventDefault`，避免触发 HiFox 全局快捷键/快捷键面板；输入框同样 `stopPropagation`；FAB 使用 `pointer-events: auto`，其余容器 `pointer-events: none`。

**`overlay.js`（VoyanTest 页面）**

- 仅在 `http(s)` 页面且非 `*.hifox.com` 时渲染；Shadow DOM 内右下角紧凑胶囊「返回 HiFox」（绿色播放徽标 + 文字，宽约 135px）。
- 点击胶囊调用 `window.__voyantestOverlay.close()`；主进程通过 `executeJavaScript("window.__VOYANTEST_TARGET__.open=...")` 控制显示/隐藏（返回时同时隐藏目标 FAB）。
- 不覆盖登录页按钮区域；VoyanTest 页面自身样式不受影响。

### IPC 契约

| 通道 | 方向 | 载荷 | 返回 |
| --- | --- | --- | --- |
| `voyantest:config` | renderer→main | — | `{baseUrl}` |
| `voyantest:test` | renderer→main | `{url}` | `{ok, status?, error?}` |
| `voyantest:set-url` | renderer→main | `{url}` | `{ok, baseUrl?, error?}` |
| `voyantest:open` | renderer→main | `{path}`（见下表） | `{ok, route?, error?}` |
| `voyantest:close` | renderer→main | — | `{ok, open?}` |
| `voyantest:state` | renderer→main | — | `{open, route, baseUrl}` |

模块与路由（`ROUTES`）：

| 模块 | VoyanTest 路由 |
| --- | --- |
| 录制回放 | `/recordings` |
| UI 用例 | `/testcases/functional` |
| 执行中心 | `/execution_center` |
| 执行报告 | `/reports` |
| 首页/状态 | `/dashboard` |

## 4. 构建

前置：Node.js ≥ 18（与构建机一致即可）、解包好的上游 AppDir、`appimagetool`（可 AppImage 自解包）。

```bash
# 1) 安装构建依赖（@electron/asar 4.3.4）
cd integrations/hifox-voyantest
npm install

# 2) 准备上游 AppDir（例：把上游 Linux AppImage 解开）
#    本机验证用路径：/tmp/hifox-linux/squashfs-root
#    解包方式：HiFox-0.4.595-x86_64.AppImage --appimage-extract

# 3) 构建（AppDir 默认 /tmp/hifox-vt-build/AppDir；appimagetool 位于 /tmp/hifox-build/squashfs-root）
UPSTREAM_APPDIR=/tmp/hifox-linux/squashfs-root bash scripts/build_appimage.sh

# 产物：dist/HiFox-0.4.595-voyantest-x86_64.AppImage（+ .sha256）
```

可选环境变量：

- `UPSTREAM_APPDIR`：上游解包目录（默认 `/tmp/hifox-linux/squashfs-root`）
- `APPIMAGE_TOOL`：appimagetool 可执行文件（默认 `/tmp/hifox-build/squashfs-root/AppRun`；也可用系统 `appimagetool`）
- `WORK_DIR`：构建中间目录（默认 `/tmp/hifox-vt-build`）
- `OUT_DIR`：产物输出目录（默认 `./dist`）
- `ARCH`：默认 `x86_64`
- `NODE_PATH`：若 `@electron/asar` 装在别处，可指向 `node_modules` 目录

`patch.cjs` 可单独对已有 AppDir 运行（`node scripts/patch.cjs <AppDir>`），便于调试注入；它会自动备份 `HiFox.asar` 为 `HiFox.asar.orig.voyantest`（已存在则跳过）。

## 5. 本机验证环境（2026-12-16）

- OS：Linux x64（无 X server，无 Xvfb）；`weston --backend=headless-backend.so --socket=wayland-hifox --width=1440 --height=900`
- 启动：`--no-sandbox --ozone-platform=wayland --disable-gpu --remote-debugging-port=9333`；`HOME=/tmp/hifox-home`
- VoyanTest：本机 8002（容器 `voyantest`，管理员 `admin`）
- 自动验证脚本：`/tmp/hifox-run/verify1.js`、`verify2.js`、`verify3.js`、`evidence.js`、`error_evidence.js`（基于 `playwright-core` 连接 CDP，不在本仓库内）
- 上游原始包/解包目录：`/vol1/@appshare/fnosBrowser/downloads/hifox/`、`/tmp/hifox-linux/squashfs-root`、`/tmp/hifox-extracted/`

关键结果摘要（详见 `docs/验收记录.md`）：

| 项 | 结果 |
| --- | --- |
| 集成层加载 | `[VoyanTest/HiFox] VoyanTest 集成已加载（Electron 43.5.1）` |
| FAB/面板 | 注入成功；面板状态 `已连接 · http://127.0.0.1:8002` |
| 覆盖层 | 四模块路由均加载 `http://127.0.0.1:8002/{recordings,testcases/functional,execution_center,reports}`；紧凑胶囊可见 |
| 登录 | 覆盖层内 `admin` 登录成功 → `/dashboard` |
| 后端不可用 | 错误页 `VoyanTest 未连接` + 错误码 + 重试；恢复地址后正常 |
| 设置/持久化 | 测试连接、保存、`<userData>/voyantest.json` 生效 |
| 返回/快捷键 | 胶囊返回、`Ctrl+Shift+U` 关闭均生效 |
| 自动更新 | `app-update.yml` 已禁用；改名后主界面正常启动 |
| 最终产物 | `HiFox-0.4.595-voyantest-x86_64.AppImage` sha256 `77c21e00…` |

## 6. 已知限制 / 未覆盖

- **未登录 HiFox 账号**：只验证了登录页/落地页（主窗口 `https://app.hifox.com/login`）。登录后的 HiFox 页面与交互未验证（需要账号/验证码）。
- **覆盖层只作用于主窗口**：如果 HiFox 通过 `window.open` 弹独立窗口（外部 OAuth、支付、系统对话框），那是一个新的 `BrowserWindow`，不在 `WebContentsView` 内，会盖在覆盖层之上。我们在覆盖层内禁止了 `window.open`，但 HiFox 自身页面若打开独立窗口不受影响。
- **覆盖层是全窗口尺寸**：打开时覆盖 HiFox 整个内容区；顶部标题栏（`titleBarStyle: hidden` 的原生区域）和底部状态栏仍然露出。此时主窗口 `Page.captureScreenshot` 会因被遮挡而挂起；用 CDP 分别截 overlay 目标或关闭后再截。
- **自动更新的禁用是“改名配置”级别**：如果 HiFox 未来内置硬编码更新地址或强制校验，改名可能无效；当前运行日志无更新报错。若要让 patched `HiFox.asar` 更稳，可进一步分析主 jsc 的更新逻辑。
- **未改 `entry.js`**：`TASK_ENV_*`、`appres://` 协议、多实例与 `resources/resources/bin/hifox` CLI 保持原样；`hifox` CLI 未做本地登录验证（默认 `~/.hifox` 未建立）。
- **跨平台**：只构建/验证了 Linux x64 AppImage。Windows 上游包是 `HiFox-0.4.595-setup.exe`（NSIS，145MB），macOS 未下载；打包流程可以复用 `patch.cjs`，但需要 Windows/macOS 构建环境与签名/安装包重打（未做）。
- **HiFox 和 VoyanTest 共用 Electron 默认会话**：不同源，Cookie/localStorage 隔离；但 `session` 级的权限/代理/下载设置会共享，如果 VoyanTest 页面需要特定代理/下载行为，需要另设 partition（当前未设）。
- **离线/内部环境**：HiFox 主窗口本身依赖 `https://app.hifox.com` 可达；VoyanTest 服务需从 HiFox 所在机器可达。
- **未改上游界面语言/主题**：VoyanTest 覆盖层使用自己的界面；HiFox 页面保持原语言（英文登录页）。

## 7. 故障排查

| 现象 | 排查 |
| --- | --- |
| 右下角没有绿色「UI 自动化」按钮 | 是否在 `https://app.hifox.com` 域名下（登录后）；窗口宽度是否 ≥700；看 `~/.config/HiFox/logs` 或启动终端是否有 `[VoyanTest/HiFox]` 日志；确认注入成功后重启 HiFox |
| 面板「未连接」 | `curl http://127.0.0.1:8002/health`；设置里点「测试连接」；检查 HiFox 所在机器到 VoyanTest 的网络 |
| 覆盖层显示「VoyanTest 未连接」 | 错误页会显示实际尝试的 URL 与错误码；修正后端地址后点「重试加载」或重新打开模块 |
| 无法登录 VoyanTest | 覆盖层就是 VoyanTest 登录页；用管理员或普通账号登录；首次部署注意初始密码 |
| 覆盖层打开后看不到 HiFox 顶部/底部 | 属正常：覆盖层覆盖内容区，标题栏与状态栏保留；用「返回 HiFox」或 `Ctrl+Shift+U` 关闭 |
| 启动报错 `libfuse` / 无 FUSE | 用 `--appimage-extract-and-run`，或解包后运行 `squashfs-root/AppRun` |
| 启动崩溃（`SIGSEGV`/`SIGTRAP`） | 纯 headless 下 Electron 43 `--ozone-platform=headless` 会崩溃；使用 weston（`--ozone-platform=wayland`）或 Xvfb/X11 桌面；不要用 `--headless` |
| 更新把集成覆盖了 | 确认 `resources/app-update.yml` 不存在、存在 `app-update.yml.voyantest-disabled`；重新运行 `patch.cjs` 或重装集成版 |

## 8. 重新构建与再发布（内部）

1. 上游升级：替换 `UPSTREAM_APPDIR` 为新版 AppImage 解包目录；先检查 `app.asar/main` 入口、`HiFox.asar/main/index.js` 与 `preload/index.js` 是否仍匹配注入点；跑 `patch.cjs`，看 AppDir 内 `main/voyantest.js` 等是否存在、`HiFox.asar` 是否含注入标记。
2. 改 UI/逻辑：改 `src/main/voyantest.js` 与 `src/preload/{launcher,overlay}.js`，重建；注意 `launcher.js` 通过 `fs.readFileSync` 内联进 `preload/index.js`，改完必须重建 AppImage。
3. 测试：至少跑 `verify1.js`–`verify3.js` + `evidence.js` 的 FAB/面板/四模块/错误页/返回/快捷键；无显示环境用 weston + CDP 9333。
4. 交付：按 `docs/验收记录.md` 的清单生成交付目录与 sha256；不要提交 `node_modules/`、`dist/`、`*.log`（已在 `.gitignore`）。

## 9. 许可与合规

- HiFox 为第三方软件，本集成仅用于内部验证/演示；修改版不对外分发，不改 HiFox 品牌/版权声明。
- VoyanTest 自身代码按仓库许可；本项目未复制 HiFox 业务代码，仅在运行时注入集成脚本并重打包 asar（含原 `index.jsc` 等）。
- 上游 `LICENSE`/`LICENSES.chromium.html` 随 AppImage 保留。
