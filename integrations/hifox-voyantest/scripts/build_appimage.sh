#!/usr/bin/env bash
# Build a VoyanTest-embedded HiFox AppImage from an extracted upstream AppDir.
#
# Prerequisites (all already present in this environment):
#   - extracted official HiFox AppDir, default: /tmp/hifox-linux/squashfs-root
#   - @electron/asar: run `npm install` in this directory once
#   - appimagetool extracted AppRun, default: /tmp/hifox-build/squashfs-root/AppRun
#
# Usage:
#   bash scripts/build_appimage.sh [output.AppImage]
#
# Env overrides:
#   HIFOX_ORIG_APP     extracted upstream AppDir (contains AppRun, hifox, resources/HiFox.asar)
#   HIFOX_BUILD_DIR    working directory for the patched AppDir (default /tmp/hifox-vt-build)
#   APPIMAGETOOL       appimagetool AppRun path
#   APPIMAGETOOL_BIN   directory containing mksquashfs for appimagetool
#   NODE_PATH          where @electron/asar can be resolved
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ORIG_APP="${HIFOX_ORIG_APP:-/tmp/hifox-linux/squashfs-root}"
WORK="${HIFOX_BUILD_DIR:-/tmp/hifox-vt-build}"
APP="$WORK/AppDir"
OUT="${1:-$HERE/dist/HiFox-0.4.595-voyantest-x86_64.AppImage}"
APPIMAGETOOL="${APPIMAGETOOL:-/tmp/hifox-build/squashfs-root/AppRun}"
APPIMAGETOOL_BIN="${APPIMAGETOOL_BIN:-/tmp/hifox-build/squashfs-root/usr/bin}"
NODE_PATH="${NODE_PATH:-/tmp/hifox-build/node_modules}"

if [ ! -f "$ORIG_APP/AppRun" ] || [ ! -f "$ORIG_APP/resources/HiFox.asar" ]; then
  echo "找不到上游 HiFox AppDir: $ORIG_APP" >&2
  echo "请先从 HiFox 官方 Linux 包解包（--appimage-extract），并设置 HIFOX_ORIG_APP。" >&2
  exit 1
fi
if [ ! -f "$APPIMAGETOOL" ]; then
  echo "找不到 appimagetool: $APPIMAGETOOL（可用 APPIMAGETOOL 指定）" >&2
  exit 1
fi

echo "[build] 复制上游 AppDir -> $APP"
rm -rf "$APP"
mkdir -p "$APP" "$(dirname "$OUT")" "$WORK"
cp -a "$ORIG_APP/." "$APP/"

echo "[build] 注入 VoyanTest 集成"
NODE_PATH="$NODE_PATH" node "$HERE/scripts/patch.cjs" --app-root "$APP" --src "$HERE"

# Include user-facing readme next to the binary for people who extract the AppImage.
if [ -f "$HERE/VOYANTEST-README.md" ]; then
  cp "$HERE/VOYANTEST-README.md" "$APP/VOYANTEST-README.md"
fi

echo "[build] 生成 AppImage -> $OUT"
export PATH="$APPIMAGETOOL_BIN:$PATH"
export ARCH=x86_64
rm -f "$OUT"
# --no-appstream avoids needing appstreamcli; appimagetool is run from its
# extracted AppDir (works without FUSE).
"$APPIMAGETOOL" --no-appstream "$APP" "$OUT"

echo "[build] 校验产物"
ls -lh "$OUT"
if command -v sha256sum >/dev/null 2>&1; then
  sha256sum "$OUT" | tee "$OUT.sha256"
fi
echo "[build] 完成。若系统无 FUSE，可用: chmod +x \"$OUT\" && \"$OUT\" --appimage-extract-and-run"
