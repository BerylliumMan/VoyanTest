#!/bin/bash
# 打包 VoyanTest 桌面客户端（Linux x64）：Electron 运行时 + 桌面外壳 + 本地引擎（含 venv 与前端构建）
# 用法: desktop/scripts/package-linux.sh [输出目录]
# 默认输出: release/VoyanTest-linux-x64
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${1:-$ROOT/release/VoyanTest-linux-x64}"
DESKTOP="$ROOT/desktop"
ELECTRON_DIST="$DESKTOP/node_modules/electron/dist"

if [ ! -x "$ELECTRON_DIST/electron" ]; then
  echo "缺少 Electron 运行时，请先: cd desktop && npm install" >&2
  exit 1
fi
for d in "$ROOT/app" "$ROOT/core" "$ROOT/agent" "$ROOT/venv" "$ROOT/frontend/dist"; do
  [ -e "$d" ] || { echo "缺少本地引擎组件: $d" >&2; exit 1; }
done

echo "[1/4] 复制 Electron 运行时 -> $OUT"
rm -rf "$OUT"
mkdir -p "$OUT/resources/app"
cp -a "$ELECTRON_DIST/." "$OUT/"
mv "$OUT/electron" "$OUT/VoyanTest"
rm -f "$OUT/resources/default_app.asar"

echo "[2/4] 复制桌面外壳"
cp -a "$DESKTOP/package.json" "$DESKTOP/main.js" "$DESKTOP/preload-setup.js" \
      "$DESKTOP/setup.html" "$DESKTOP/splash.html" "$DESKTOP/assets" "$OUT/resources/app/"
mkdir -p "$OUT/resources/app/node_modules"
# pg 及其传递依赖（不含 Electron 运行时）
rsync -a --exclude 'electron' --exclude '.bin' "$DESKTOP/node_modules/" "$OUT/resources/app/node_modules/"

echo "[3/4] 复制本地引擎（app/core/agent/venv/frontend/dist/alembic）"
ENGINE="$OUT/resources/engine"
mkdir -p "$ENGINE/frontend"
rsync -a --exclude '__pycache__' --exclude '.pytest_cache' \
      "$ROOT/app" "$ROOT/core" "$ROOT/agent" "$ROOT/alembic" "$ROOT/alembic.ini" "$ENGINE/"
[ -d "$ROOT/data" ] && rsync -a --exclude '__pycache__' "$ROOT/data" "$ENGINE/" || true
rsync -a "$ROOT/venv" "$ENGINE/"
rsync -a "$ROOT/frontend/dist" "$ENGINE/frontend/"
[ -f "$ROOT/voyan_cli.py" ] && cp "$ROOT/voyan_cli.py" "$ENGINE/" || true

cat > "$OUT/VoyanTest.sh" <<'LAUNCH'
#!/bin/bash
# VoyanTest 桌面客户端启动器。
# 说明：本机以普通用户运行且 chrome-sandbox 未 setuid 时需 --no-sandbox；如需启用 Chromium 沙箱，
# 请由管理员 chown root:root chrome-sandbox && chmod 4755 chrome-sandbox，然后移除下面的 --no-sandbox。
DIR="$(cd "$(dirname "$0")" && pwd)"
ARGS=(--no-sandbox --disable-gpu)
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -z "${DISPLAY:-}" ]; then
  ARGS+=(--ozone-platform=wayland)
fi
exec "$DIR/VoyanTest" "${ARGS[@]}" "$@"
LAUNCH
chmod +x "$OUT/VoyanTest.sh"

cat > "$OUT/README.txt" <<'README'
VoyanTest 桌面客户端（Linux x64）
=================================
所有测试操作（录制、用例、生成、执行、报告、质量分析）均在客户端本地完成；
服务端只保留 PostgreSQL 数据存储，不再需要 Web/API 容器。

启动: ./VoyanTest.sh
首次启动会进入「连接你的数据存储」窗口，填写 PostgreSQL 地址/库名/账号；
连接成功后启动本地引擎并打开客户端（本地引擎只监听 127.0.0.1 的随机端口）。

数据: 用户配置与会话在 ~/.config/VoyanTest（可用 VOYANTEST_USER_DATA 覆盖）。
环境变量:
  VOYANTEST_STORAGE_HOST/PORT/DB/USER/PASSWORD  首次连接窗口的默认值
  VOYANTEST_ENGINE_ROOT                        覆盖本地引擎目录（默认 resources/engine）
  VOYANTEST_PYTHON                             覆盖本地引擎 Python（默认 resources/engine/venv/bin/python）
  VOYANTEST_USER_DATA                          客户端配置目录
无头/远程桌面: 需要可用的 Wayland（或 X11）显示服务；无显示器环境可用
  weston --backend=headless-backend.so --socket=wayland-vt --width=1440 --height=900
  XDG_RUNTIME_DIR=/tmp/xdg-runtime WAYLAND_DISPLAY=wayland-vt ./VoyanTest.sh --remote-debugging-port=9444
README

if [ -f "$ROOT/docs/095-桌面客户端.md" ]; then
  mkdir -p "$OUT/docs/screenshots/095"
  cp "$ROOT/docs/095-桌面客户端.md" "$OUT/docs/"
  cp -a "$ROOT/docs/screenshots/095/." "$OUT/docs/screenshots/095/"
fi
if [ -f "$ROOT/docs/096-harness工作台.md" ]; then
  mkdir -p "$OUT/docs/screenshots/096"
  cp "$ROOT/docs/096-harness工作台.md" "$OUT/docs/"
  cp -a "$ROOT/docs/screenshots/096/." "$OUT/docs/screenshots/096/"
fi
if [ -f "$ROOT/docs/097-harness-p1.md" ]; then
  mkdir -p "$OUT/docs/screenshots/097"
  cp "$ROOT/docs/097-harness-p1.md" "$OUT/docs/"
  cp -a "$ROOT/docs/screenshots/097/." "$OUT/docs/screenshots/097/"
fi
echo "[4/4] 完成: $OUT"
du -sh "$OUT" "$OUT/resources/engine" "$OUT/resources/app"
