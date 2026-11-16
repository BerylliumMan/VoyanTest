"""064：前端仓库同步与路由扫描落库。"""

from __future__ import annotations

import logging
import shutil
from asyncio import to_thread
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ui_page import FrontendRepoBinding, UiPage
from app.security.encryption import decrypt_value
from app.tz import now as tz_now
from core.git_sync import (
    GitSyncError,
    RepoAuth,
    clone_repository,
    head_commit,
    mask_url,
    update_repository,
)
from core.ui_scan.route_scanner import scan_repository

logger = logging.getLogger(__name__)

UI_REPO_ROOT = Path("data/ui_repos")


def repo_workdir(project_id: int) -> str:
    return str(UI_REPO_ROOT / str(project_id))


def binding_auth(binding: FrontendRepoBinding) -> RepoAuth | None:
    if not binding.auth_secret:
        return None
    try:
        secret = decrypt_value(binding.auth_secret)
    except Exception:
        raise GitSyncError("仓库凭据无法解密，请重新保存凭据") from None
    if binding.auth_type == "ssh_key":
        return RepoAuth(kind="ssh", secret=secret)
    if ":" in secret and "\n" not in secret:
        head, tail = secret.split(":", 1)
        if head and " " not in head:
            return RepoAuth(kind="https", username=head, secret=tail)
    return RepoAuth(kind="https", secret=secret)


def _remote_url(workdir: str) -> str | None:
    try:
        from dulwich.repo import Repo

        return Repo(workdir).get_config().get(("remote", "origin"), "url")
    except Exception:  # noqa: BLE001
        return None


def _clean_workdir(workdir: str) -> None:
    path = Path(workdir)
    if not path.is_dir():
        return
    if head_commit(workdir):
        return
    for child in path.iterdir():
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)


async def _ensure_repo(binding: FrontendRepoBinding) -> str:
    workdir = repo_workdir(int(binding.project_id))
    Path(workdir).mkdir(parents=True, exist_ok=True)
    # 前端仓库地址变更后旧 workdir 的 origin 会冲突，直接重建
    if head_commit(workdir) and _remote_url(workdir) not in (None, binding.repo_url):
        shutil.rmtree(workdir, ignore_errors=True)
        Path(workdir).mkdir(parents=True, exist_ok=True)
    _clean_workdir(workdir)
    auth = binding_auth(binding)

    def _sync() -> str:
        if head_commit(workdir):
            update_repository(
                workdir,
                binding.repo_url,
                branch=binding.branch or "main",
                auth=auth,
            )
        else:
            clone_repository(
                binding.repo_url,
                workdir,
                branch=binding.branch or "main",
                auth=auth,
                depth=1,
            )
        return head_commit(workdir) or ""

    return await to_thread(_sync)


async def sync_binding(db: AsyncSession, binding: FrontendRepoBinding) -> dict:
    """克隆/更新前端仓库，扫描路由并 upsert。失败抛 GitSyncError。"""
    try:
        commit = await _ensure_repo(binding)
    except GitSyncError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise GitSyncError(f"拉取前端仓库失败: {exc}") from exc

    scan = await to_thread(
        scan_repository,
        repo_workdir(int(binding.project_id)),
        binding.source_root,
    )

    rows = (
        await db.execute(select(UiPage).where(UiPage.project_id == int(binding.project_id)))
    ).scalars().all()
    existing = {r.route: r for r in rows}
    seen: set[str] = set()
    added = updated = 0
    for entry in scan.routes:
        seen.add(entry.route)
        row = existing.get(entry.route)
        if row is None:
            row = UiPage(
                project_id=int(binding.project_id),
                route=entry.route,
                name=entry.name or entry.route,
                component_path=entry.component_path,
                status=entry.status,
                last_seen_commit=commit,
            )
            db.add(row)
            added += 1
        else:
            changed = (
                row.name != (entry.name or row.name)
                or row.component_path != entry.component_path
                or row.status != entry.status
                or row.last_seen_commit != commit
            )
            row.name = entry.name or row.name
            row.component_path = entry.component_path or row.component_path
            row.status = entry.status
            row.last_seen_commit = commit
            if changed:
                updated += 1

    offline = 0
    for route, row in existing.items():
        if route not in seen and row.status != "offline":
            row.status = "offline"
            offline += 1

    binding.last_commit = commit
    binding.last_sync_at = tz_now()
    binding.last_error = None
    await db.commit()

    return {
        "status": "success",
        "framework": scan.framework,
        "routes_found": len(scan.routes),
        "added": added,
        "updated": updated,
        "offline": offline,
        "commit": commit,
        "warnings": scan.warnings,
        "repo": mask_url(binding.repo_url),
    }
