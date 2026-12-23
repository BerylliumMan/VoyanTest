# VoyanTest Desktop（095/096）

桌面客户端 = Electron 外壳 + 本地 FastAPI 引擎 + 内嵌 React 前端；所有测试操作在本机完成，
服务端只保留 PostgreSQL 作为数据存储。095 见 [`../docs/095-桌面客户端.md`](../docs/095-桌面客户端.md)，
096（Harness 工作台、登录后默认 `/harness`）见 [`../docs/096-harness工作台.md`](../docs/096-harness工作台.md)。

## 开发运行

```bash
# 仓库根目录
cd desktop && npm install
./node_modules/electron/dist/electron .          # 有桌面环境
# 无头（本机验证方式）
weston --backend=headless-backend.so --socket=wayland-vt --width=1440 --height=900 &
WAYLAND_DISPLAY=wayland-vt ./node_modules/electron/dist/electron . \
  --no-sandbox --ozone-platform=wayland --disable-gpu --remote-debugging-port=9444
```

首次启动会打开「连接你的数据存储」窗口，填写 PostgreSQL 主机/端口/库名/账号密码；
测试连接通过后保存到 `~/.config/VoyanTest/config.json`（0600），随后启动本地引擎
（`127.0.0.1` 随机端口）并打开主窗口。菜单「存储连接设置」可随时重配。

可选环境变量：

| 变量 | 用途 |
|---|---|
| `VOYANTEST_USER_DATA` | 配置/日志目录（默认 `~/.config/VoyanTest`） |
| `VOYANTEST_STORAGE_HOST/PORT/DB/USER/PASSWORD` | 首次连接窗口预填值 |
| `VOYANTEST_ENGINE_ROOT` | 本地引擎根目录（开发默认仓库根；打包默认 `resources/engine`） |
| `VOYANTEST_PYTHON` | 指定引擎 Python |
| `VOYANTEST_SETUP_ONLY=1` | 只显示连接窗口 |
| `VOYANTEST_STORAGE_ONLY=1` | 存储自检后退出 |

## 打包

```bash
desktop/scripts/package-linux.sh                 # 输出 release/VoyanTest-linux-x64
desktop/scripts/package-linux.sh /path/out       # 自定义输出目录
```

产物为 `VoyanTest`（Electron 运行时，已改名）+ `VoyanTest.sh` 启动器 + `resources/app`（桌面外壳）+
`resources/engine`（本地引擎：`app/core/agent/venv/frontend/dist/alembic`）。启动器会按需加
`--no-sandbox --disable-gpu`，Wayland 无 X11 时加 `--ozone-platform=wayland`。

> 说明：`chrome-sandbox` 未 setuid，普通用户需要 `--no-sandbox`；如需沙箱请 root 执行
> `chown root:root chrome-sandbox && chmod 4755 chrome-sandbox` 后移除启动器里的 `--no-sandbox`。
> 目前仅验证 Linux x64；`venv` 绑定本机 Python 3.11，跨机分发要求兼容的 Python 运行时。
