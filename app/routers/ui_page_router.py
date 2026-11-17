"""064：前端页面扫描 / 采集 / UI 用例生成导入。"""

from __future__ import annotations

import logging
from asyncio import to_thread
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user, get_user_project_filter, log_audit
from app.database import get_async_db
from app.models.ui_page import FrontendRepoBinding, UiGenerationSession, UiPage
from app.security.encryption import encrypt_value
from app.services import ui_case_gen, ui_capture, ui_impact, ui_sync
from core.git_sync import GitSyncError, ls_remote

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")
AuthType = Literal["https_token", "ssh_key"]


def _ensure_project(user: Any, project_id: int) -> None:
    allowed = get_user_project_filter(user)
    if allowed is not None and int(project_id) not in allowed:
        raise HTTPException(status_code=403, detail="无权访问该项目")


def _clean_source_root(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip().strip("/")
    if not value:
        return None
    if ".." in value.split("/"):
        raise HTTPException(status_code=400, detail="源码目录不能包含 ..")
    return value


class FrontendRepoIn(BaseModel):
    project_id: int
    repo_url: str = Field(min_length=1, max_length=500)
    branch: str = Field(default="main", max_length=200)
    auth_type: AuthType = "https_token"
    auth_secret: str | None = None
    source_root: str | None = Field(default=None, max_length=300)


class FrontendRepoPatch(BaseModel):
    repo_url: str | None = Field(default=None, min_length=1, max_length=500)
    branch: str | None = Field(default=None, max_length=200)
    auth_type: AuthType | None = None
    auth_secret: str | None = None
    source_root: str | None = Field(default=None, max_length=300)


class CaptureIn(BaseModel):
    project_id: int
    environment_id: int
    page_ids: list[int] = Field(default_factory=list)
    force: bool = False


class GenerateIn(BaseModel):
    project_id: int
    environment_id: int | None = None
    page_ids: list[int] = Field(min_length=1)
    requirement: str = Field(default="", max_length=5000)
    max_per_page: int = Field(default=2, ge=1, le=2)


class ImportIn(BaseModel):
    selected_ids: list[str] | None = None
    module_id: int | None = None


def _serialize_binding(b: FrontendRepoBinding) -> dict:
    return {
        "project_id": b.project_id,
        "repo_url": b.repo_url,
        "branch": b.branch,
        "auth_type": b.auth_type,
        "has_secret": bool(b.auth_secret),
        "source_root": b.source_root,
        "last_sync_at": b.last_sync_at,
        "last_commit": b.last_commit,
        "last_error": b.last_error,
    }


def _serialize_page(p: UiPage) -> dict:
    return {
        "id": p.id,
        "project_id": p.project_id,
        "route": p.route,
        "name": p.name,
        "component_path": p.component_path,
        "page_title": p.page_title,
        "status": p.status,
        "elements": p.elements or [],
        "elements_count": len(p.elements or []),
        "screenshot_path": p.screenshot_path,
        "last_seen_commit": p.last_seen_commit,
        "last_crawled_at": p.last_crawled_at,
    }


async def _load_binding(db: AsyncSession, project_id: int) -> FrontendRepoBinding | None:
    return (
        await db.execute(
            select(FrontendRepoBinding).where(FrontendRepoBinding.project_id == int(project_id))
        )
    ).scalar_one_or_none()


@router.get("/ui-pages/repos/{project_id}")
async def get_frontend_repo(
    project_id: int,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
) -> dict:
    _ensure_project(user, project_id)
    binding = await _load_binding(db, project_id)
    return {"binding": _serialize_binding(binding) if binding else None}


@router.post("/ui-pages/repos", status_code=201)
async def bind_frontend_repo(
    body: FrontendRepoIn,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
) -> dict:
    _ensure_project(user, body.project_id)
    if await _load_binding(db, body.project_id):
        raise HTTPException(status_code=409, detail="该项目已绑定前端仓库")
    binding = FrontendRepoBinding(
        project_id=body.project_id,
        repo_url=body.repo_url.strip(),
        branch=(body.branch or "main").strip(),
        auth_type=body.auth_type,
        auth_secret=encrypt_value(body.auth_secret) if body.auth_secret else None,
        source_root=_clean_source_root(body.source_root),
        created_by=getattr(user, "id", None),
    )
    db.add(binding)
    await db.commit()
    await db.refresh(binding)
    return _serialize_binding(binding)


@router.put("/ui-pages/repos/{project_id}")
async def update_frontend_repo(
    project_id: int,
    body: FrontendRepoPatch,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
) -> dict:
    _ensure_project(user, project_id)
    binding = await _load_binding(db, project_id)
    if not binding:
        raise HTTPException(status_code=404, detail="尚未绑定前端仓库")
    data = body.model_dump(exclude_unset=True)
    if "repo_url" in data and data["repo_url"]:
        binding.repo_url = data["repo_url"].strip()
    if "branch" in data and data["branch"]:
        binding.branch = data["branch"].strip()
    if "auth_type" in data and data["auth_type"]:
        binding.auth_type = data["auth_type"]
    if data.get("auth_secret"):
        binding.auth_secret = encrypt_value(data["auth_secret"])
    if "source_root" in data:
        binding.source_root = _clean_source_root(data["source_root"])
    await db.commit()
    await db.refresh(binding)
    return _serialize_binding(binding)


@router.post("/ui-pages/repos/{project_id}/test")
async def test_frontend_repo(
    project_id: int,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
) -> dict:
    _ensure_project(user, project_id)
    binding = await _load_binding(db, project_id)
    if not binding:
        raise HTTPException(status_code=404, detail="尚未绑定前端仓库")
    try:
        auth = ui_sync.binding_auth(binding)
        refs = await to_thread(
            ls_remote, binding.repo_url, auth=auth, timeout=20
        )
    except GitSyncError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"连接失败: {exc}") from exc
    return {"ok": True, "refs": len(refs), "head": next(iter(refs.values()), None)}


@router.post("/ui-pages/repos/{project_id}/sync")
async def sync_frontend_repo(
    project_id: int,
    wait: bool = True,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
) -> dict:
    _ensure_project(user, project_id)
    binding = await _load_binding(db, project_id)
    if not binding:
        raise HTTPException(status_code=404, detail="尚未绑定前端仓库")
    try:
        result = await ui_sync.sync_binding(db, binding)
        await log_audit(
            db, getattr(user, "id", None), "ui_pages.sync",
            {"project_id": project_id, "routes": result.get("routes_found")},
        )
        return result
    except GitSyncError as exc:
        binding.last_error = str(exc)[:2000]
        await db.commit()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("前端仓库扫描失败 project=%s", project_id)
        binding.last_error = str(exc)[:2000]
        await db.commit()
        raise HTTPException(status_code=500, detail=f"扫描失败: {exc}") from exc




class ImpactIn(BaseModel):
    project_id: int
    changed_files: list[str] = Field(min_length=1, max_length=200)
    environment_id: int | None = None
    use_llm: bool = True
    include_llm: bool = False
    llm_min_confidence: float | None = Field(default=None, ge=0, le=1)


@router.post("/ui-pages/impact/preview")
async def preview_impact(
    payload: ImpactIn,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    _ensure_project(user, payload.project_id)
    return await ui_impact.preview_impact(
        db, payload.project_id, payload.changed_files, use_llm=payload.use_llm
    )


@router.post("/ui-pages/impact/run")
async def run_impact(
    payload: ImpactIn,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    _ensure_project(user, payload.project_id)
    try:
        result = await ui_impact.run_impact(
            db,
            project_id=payload.project_id,
            changed_files=payload.changed_files,
            environment_id=payload.environment_id,
            user_id=user.id,
            include_llm=payload.include_llm,
            llm_min_confidence=payload.llm_min_confidence,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await log_audit(db, user.id, "ui_pages.impact_run", {"project_id": payload.project_id, "batch_id": result["batch_id"], "cases": len(result["case_ids"])})
    return result

@router.get("/ui-pages")
async def list_ui_pages(
    project_id: int,
    status: str | None = None,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
) -> dict:
    _ensure_project(user, project_id)
    stmt = select(UiPage).where(UiPage.project_id == int(project_id))
    if status:
        stmt = stmt.where(UiPage.status == status)
    rows = (await db.execute(stmt.order_by(UiPage.route))).scalars().all()
    return {"total": len(rows), "items": [_serialize_page(p) for p in rows]}


@router.get("/ui-pages/coverage")
async def ui_page_coverage(
    project_id: int,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
) -> dict:
    _ensure_project(user, project_id)
    return await ui_case_gen.coverage(db, project_id)


@router.get("/ui-pages/{page_id}")
async def get_ui_page(
    page_id: int,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
) -> dict:
    row = await db.get(UiPage, page_id)
    if not row:
        raise HTTPException(status_code=404, detail="页面不存在")
    _ensure_project(user, row.project_id)
    return _serialize_page(row)


@router.post("/ui-pages/capture")
async def capture_ui_pages(
    body: CaptureIn,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
) -> dict:
    _ensure_project(user, body.project_id)
    stmt = select(UiPage).where(
        UiPage.project_id == int(body.project_id),
        UiPage.id.in_(body.page_ids or []),
    )
    pages = (await db.execute(stmt.order_by(UiPage.route))).scalars().all()
    if len(pages) != len(set(body.page_ids or [])):
        raise HTTPException(status_code=404, detail="部分页面不存在或不属于该项目")
    todo = [p for p in pages if body.force or not p.last_crawled_at]
    if not todo:
        return {"captured": 0, "failed": 0, "warnings": ["所选页面均已采集"], "items": []}
    return await ui_capture.capture_pages(
        db,
        project_id=body.project_id,
        environment_id=body.environment_id,
        pages=todo,
    )


@router.post("/ui-pages/generate")
async def generate_ui_cases(
    body: GenerateIn,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
) -> dict:
    _ensure_project(user, body.project_id)
    stmt = select(UiPage).where(
        UiPage.project_id == int(body.project_id),
        UiPage.id.in_(body.page_ids),
    )
    pages = (await db.execute(stmt.order_by(UiPage.route))).scalars().all()
    if len(pages) != len(set(body.page_ids)):
        raise HTTPException(status_code=404, detail="部分页面不存在或不属于该项目")
    ready = [p for p in pages if p.status == "active" and p.elements]
    if not ready:
        raise HTTPException(status_code=400, detail="所选页面尚未采集控件，请先采集")
    try:
        result = await ui_case_gen.generate_for_pages(
            db,
            project_id=body.project_id,
            environment_id=body.environment_id,
            pages=ready,
            requirement=body.requirement,
            max_per_page=body.max_per_page,
            user_id=getattr(user, "id", None),
        )
        await log_audit(
            db, getattr(user, "id", None), "ui_pages.generate",
            {"project_id": body.project_id, "pages": len(ready), "cases": len(result.get("cases") or [])},
        )
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("UI 用例生成失败 project=%s", body.project_id)
        raise HTTPException(status_code=502, detail=f"生成失败: {exc}") from exc


@router.post("/ui-pages/generate/{session_id}/import")
async def import_ui_cases(
    session_id: str,
    body: ImportIn,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
) -> dict:
    session = await db.get(UiGenerationSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _ensure_project(user, session.project_id)
    if session.status != "completed":
        raise HTTPException(status_code=400, detail="生成尚未完成")
    result = await ui_case_gen.import_generated(
        db,
        session=session,
        selected_ids=body.selected_ids,
        module_id=body.module_id,
    )
    await log_audit(
        db, getattr(user, "id", None), "ui_pages.import",
        {"project_id": session.project_id, "imported": result.get("imported_count")},
    )
    return result
