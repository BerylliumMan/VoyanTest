# HiFox × VoyanTest 使用说明（终端用户）

本安装包是 **HiFox 0.4.595 的集成修改版**：在 HiFox 桌面端里嵌入 VoyanTest 的「录制回放 / UI 用例 / 执行中心 / 执行报告」四个界面，方便在同一个窗口里一边使用 HiFox、一边做 UI 自动化。

> 适用：Linux x64 桌面（Wayland/X11 均可，无显示器的服务器需自行准备虚拟显示）。
> 本包为内部演示/验证用修改版，**不是 HiFox 官方发行版**；自动更新已关闭。

## 1. 启动前准备

1. 确认本机已有可访问的 VoyanTest 服务，默认地址 `http://127.0.0.1:8002`。
   例如在 VoyanTest 部署目录确认：`curl -s http://127.0.0.1:8002/health` 返回 `{"status":"ok",...}`。
2. 首次登录 VoyanTest 的账号（默认管理员 `admin`，初始密码见部署方提供的 `DEFAULT_ADMIN_PASSWORD`）。
   如果未登录，覆盖层会显示 VoyanTest 的登录页，直接在覆盖层里登录即可。

## 2. 启动 HiFox

```bash
chmod +x HiFox-0.4.595-voyantest-x86_64.AppImage
./HiFox-0.4.595-voyantest-x86_64.AppImage
```

- 如果系统提示无法挂载 FUSE，可使用解包运行方式：
  ```bash
  ./HiFox-0.4.595-voyantest-x86_64.AppImage --appimage-extract-and-run
  ```
- 无显示器的 Linux 服务器/容器：可在 `weston`（headless）或 Xvfb 中运行；本包验收环境为
  `weston --backend=headless-backend.so --width=1440 --height=900` + `--ozone-platform=wayland --no-sandbox`。
- 启动后 HiFox 会打开登录页（`https://app.hifox.com/login`）。登录 HiFox 后进入主界面。

## 3. 打开 VoyanTest 工作台

1. 登录 HiFox 后，主窗口右下角会出现一个绿色播放图标的悬浮按钮 **「UI 自动化」**。
   （仅当窗口宽度 ≥ 700px 且页面域名属于 `*.hifox.com` 时注入。）
2. 点击它打开 **HI FOX × VOYANTEST UI 自动化工作台** 面板：
   - **录制回放** → VoyanTest `/recordings`
   - **UI 用例** → VoyanTest `/testcases/functional`
   - **执行中心** → VoyanTest `/execution_center`
   - **执行报告** → VoyanTest `/reports`
   - 顶部显示 VoyanTest 连接状态；⚙ 进入 **后端设置**；× 收起面板。
3. 点击任一模块后，VoyanTest 页面会以覆盖层形式出现在 HiFox 主窗口内，右下角仍有紧凑胶囊 **「返回 HiFox」**。
4. 点击「返回 HiFox」即可回到 HiFox 主界面；面板与覆盖层也可用快捷键 **Ctrl+Shift+U** 关闭。
   覆盖层打开时，HiFox 顶部标题栏与底部状态栏仍可见、可操作。
5. 覆盖层内就是完整的 VoyanTest 页面（登录态、路由、操作与浏览器里一致）；首次使用可能看到 VoyanTest 登录页，登录即可。

## 4. 修改 VoyanTest 服务地址

1. 点击悬浮按钮打开面板 → 点击右上角 ⚙（或底部「后端设置」）。
2. 填写地址（如 `http://192.168.1.20:8002`）→ 点击 **测试连接** → 显示「连接成功」后点击 **保存**。
3. 保存后返回面板，状态会显示新地址；覆盖层会从新地址加载。
4. 若地址不可用，覆盖层会显示 **「VoyanTest 未连接」** 错误页，提供「重试加载」和「返回 HiFox」；修正地址后重试即可。

配置保存位置（Electron userData）：

| 系统 | 配置文件 |
| --- | --- |
| Linux | `~/.config/HiFox/voyantest.json` |
| Windows | `%APPDATA%\HiFox\voyantest.json` |
| macOS | `~/Library/Application Support/HiFox/voyantest.json` |

也支持环境变量 `VOYANTEST_URL=http://host:port`（优先级最高，不改配置文件）。

## 5. 注意事项

- **自动更新已关闭**：上游 `resources/app-update.yml` 已重命名为 `app-update.yml.voyantest-disabled`，避免 HiFox 自动更新覆盖集成层。如果你手动安装/升级官方 HiFox，集成会丢失。
- 覆盖层只作用于 HiFox **主窗口**；如果 HiFox 内部弹出独立窗口（例如外部登录/支付/系统弹窗），这些窗口不在覆盖范围内。
- 覆盖层与 HiFox 共用 Electron 默认会话（default session），但站点不同源；VoyanTest 的 Cookie/本地存储仅用于 `http://127.0.0.1:8002`。
- 若面板提示「未连接」，先确认 VoyanTest 服务已启动、端口/防火墙可达；再在设置里测试连接。
- 本研究/集成基于 HiFox 0.4.595（Electron 43.5.1）离线包静态分析与实机运行，详见 `docs/逆向分析与集成报告.md`。

## 6. 停止与卸载

- 直接关闭 HiFox 窗口，或 `pkill -x hifox`。
- 本包不会修改系统全局配置；配置只保存在上述 userData 目录和构建目录。
- 可删除的缓存：`~/.config/HiFox/voyantest.json`。

## 7. 交付物清单

- `HiFox-0.4.595-voyantest-x86_64.AppImage` — 集成版安装包（sha256 见同目录 `.sha256`）
- `VOYANTEST-README.md` — 本说明
- `README.md` — 开发/构建/验证文档
- `docs/逆向分析与集成报告.md` — 逆向分析、集成架构与风险
- `docs/验收记录.md` — 真机验收步骤、结果与截图索引
- `docs/screenshots/` — 验收截图
- `source/hifox-voyantest-src.tar.gz` — 集成源码快照
