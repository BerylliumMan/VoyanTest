"""074：客户端自升级（版本检查 / 下载校验 / 暂存 / 可选应用）。

服务端下发信息：GET {server}/api/agent-updates/latest
客户端默认关闭：只有显式传 `--check-update` 或设置 `VT_AGENT_UPDATE_URL` 才检查。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

logger = logging.getLogger("agent.updater")

AGENT_DIR = Path(__file__).resolve().parent
ROOT_DIR = AGENT_DIR.parent
STAGE_DIR = ROOT_DIR / "updates"


def _read_version_file() -> str:
    for name in ("agent_version.json", os.path.join("agent", "agent_version.json")):
        p = ROOT_DIR / name
        try:
            if p.is_file():
                data = json.loads(p.read_text(encoding="utf-8"))
                v = str(data.get("version") or "").strip()
                if v:
                    return v
        except Exception:  # noqa: BLE001
            continue
    packed = ROOT_DIR / "PACKED_AT.txt"
    try:
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("version="):
                    return line.split("=", 1)[1].strip()
    except Exception:  # noqa: BLE001
        pass
    return "0.0.0"


def normalize_version(v: str) -> tuple:
    parts = []
    for piece in str(v or "").strip().lstrip("vV").split("."):
        num = ""
        for ch in piece:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num or 0))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer(remote: str, local: str) -> bool:
    return normalize_version(remote) > normalize_version(local)


def _server_update_url(server: str) -> str:
    base = (server or "").strip().rstrip("/")
    if base.startswith("ws://"):
        base = "http://" + base[5:]
    elif base.startswith("wss://"):
        base = "https://" + base[6:]
    if not base:
        return ""
    return base + "/api/agent-updates/latest"


def check_for_update(url: str | None = None, *, timeout: int = 10) -> dict:
    """查询最新版本；url 为空时取 VT_AGENT_UPDATE_URL。失败返回 available=False。"""
    target = (url or os.environ.get("VT_AGENT_UPDATE_URL", "")).strip()
    if not target:
        return {"available": False, "reason": "未配置更新地址"}
    if target.startswith("ws://") or target.startswith("wss://"):
        target = _server_update_url(target)
    elif target and not target.startswith(("http://", "https://")):
        target = "http://" + target
        if "/api/" not in target:
            target = target.rstrip("/") + "/api/agent-updates/latest"
    local = _read_version_file()
    try:
        with urlopen(target, timeout=timeout) as resp:  # noqa: S310 - 内部自升级地址
            data = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"检查更新失败: {exc}", "local_version": local}
    if not data.get("enabled"):
        return {"available": False, "reason": "服务端未启用客户端升级", "local_version": local}
    remote = str(data.get("version") or "")
    available = bool(remote) and is_newer(remote, local)
    return {
        "available": available,
        "local_version": local,
        "remote_version": remote,
        "download_url": data.get("download_url") or "",
        "sha256": (data.get("sha256") or "").lower(),
        "notes": data.get("notes") or "",
    }


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_and_stage(info: dict, *, stage_root: Path | None = None, timeout: int = 120) -> dict:
    """下载升级包并校验 SHA256，暂存到 updates/<version>/。不直接覆盖运行目录。"""
    url = (info.get("download_url") or "").strip()
    version = str(info.get("remote_version") or info.get("version") or "").strip()
    if not url:
        raise ValueError("缺少 download_url")
    stage_dir = Path(stage_root or STAGE_DIR) / (version or "latest")
    stage_dir.mkdir(parents=True, exist_ok=True)
    zip_path = stage_dir / "agent-offline.zip"
    with urlopen(url, timeout=timeout) as resp, zip_path.open("wb") as out:  # noqa: S310
        shutil.copyfileobj(resp, out)
    expected = (info.get("sha256") or "").lower()
    actual = _sha256(zip_path)
    if expected and expected != actual:
        zip_path.unlink(missing_ok=True)
        raise ValueError(f"SHA256 校验失败: 期望 {expected[:12]} 实际 {actual[:12]}")
    if not zipfile.is_zipfile(zip_path):
        zip_path.unlink(missing_ok=True)
        raise ValueError("下载文件不是合法 zip")
    meta = {
        "version": version,
        "sha256": actual,
        "zip_path": str(zip_path),
        "notes": info.get("notes") or "",
    }
    (stage_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"staged": True, **meta}


def apply_staged_update(version: str, *, stage_root: Path | None = None, backup: bool = True) -> dict:
    """解压暂存包覆盖 agent/ 与 core/（可选项；应用前备份）。"""
    stage_dir = Path(stage_root or STAGE_DIR) / (version or "latest")
    zip_path = stage_dir / "agent-offline.zip"
    if not zip_path.is_file():
        raise FileNotFoundError(f"未找到暂存包: {zip_path}")
    backup_dir = None
    if backup:
        backup_dir = Path(tempfile.mkdtemp(prefix="vt-agent-backup-"))
        for name in ("agent", "core"):
            src = ROOT_DIR / name
            if src.is_dir():
                shutil.copytree(src, backup_dir / name, dirs_exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = [n for n in zf.namelist() if n.startswith(("agent/", "core/"))]
            zf.extractall(ROOT_DIR, members=names)
    except Exception:
        if backup_dir:
            for name in ("agent", "core"):
                src = backup_dir / name
                if src.is_dir():
                    shutil.copytree(src, ROOT_DIR / name, dirs_exist_ok=True)
        raise
    return {"applied": True, "version": version, "backup_dir": str(backup_dir) if backup_dir else None}
