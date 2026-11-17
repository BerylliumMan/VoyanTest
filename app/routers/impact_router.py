"""068：影响域配置、变更预览/执行与 GitLab webhook。"""

from __future__ import annotations

import logging
import secrets
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user, get_user_project_filter, log_audit
from app.database import get_async_db
from app.models.impact import GitLabIntegration, ImpactArea
from app.services import impact_areas

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


def _ensure_project(user: Any, project_id: int) -> None:
    allowed = get_user_project_filter(user)
    if allowed is not None and int(project_id) not in allowed:
        raise HTTPException(status_code=403, detail="无权访问该项目")


class ImpactAreaIn(BaseModel):
    project_id: int
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    code_patterns: list[str] = Field(default_factory=list)
    surface_patterns: list[str] = Field(default_factory=list)
    broad: bool = False
    enabled: bool = True


class ImpactAreaPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    code_patterns: list[str] | None = None
    surface_patterns: list[str] | None = None
    broad: bool | None = None
    enabled: bool | None = None


class PreviewIn(BaseModel):
    project_id: int
    changed_files: list[str] = Field(min_length=1)


class RunIn(BaseModel):
    project_id: int
    changed_files: list[str] = Field(min_length=1)
    environment_id: int | None = None


class GitLabIn(BaseModel):
    project_id: int
    name: str = Field(min_length=1, max_length=200)
    gitlab_project: str = Field(min_length=1, max_length=300)
    branch: str | None = Field(default="main", max_length=200)
    webhook_secret: str | None = Field(default=None, max_length=200)
    environment_id: int | None = None
    enabled: bool = True


class GitLabPatch(BaseModel):
    name: str | None = None
    gitlab_project: str | None = None
    branch: str | None = None
    webhook_secret: str | None = None
    environment_id: int | None = None
    enabled: bool | None = None


class GitLabTriggerIn(BaseModel):
    changed_files: list[str] = Field(min_length=1)


def _area_dict(a: ImpactArea) -> dict:
    return {
        "id": a.id, "project_id": a.project_id, "name": a.name,
        "description": a.description,
        "code_patterns": a.code_patterns or [],
        "surface_patterns": a.surface_patterns or [],
        "broad": bool(a.broad), "enabled": bool(a.enabled),
    }


def _integration_dict(i: GitLabIntegration) -> dict:
    return {
        "id": i.id, "project_id": i.project_id, "name": i.name,
        "gitlab_project": i.gitlab_project, "branch": i.branch,
        "environment_id": i.environment_id, "enabled": bool(i.enabled),
        "last_commit_sha": i.last_commit_sha, "last_event_at": i.last_event_at,
    }


async def _get_area(db, area_id: int, user) -> ImpactArea:
    area = await db.get(ImpactArea, area_id)
    if area is None:
        raise HTTPException(status_code=404, detail="影响域不存在")
    _ensure_project(user, area.project_id)
    return area


async def _get_integration(db, integration_id: int, user=None) -> GitLabIntegration:
    row = await db.get(GitLabIntegration, integration_id)
    if row is None:
        raise HTTPException(status_code=404, detail="GitLab 集成不存在")
    if user is not None:
        _ensure_project(user, row.project_id)
    return row


@router.get("/projects/{project_id}/impact-areas")
async def list_impact_areas(project_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    _ensure_project(user, project_id)
    rows = (await db.execute(
        select(ImpactArea).where(ImpactArea.project_id == project_id).order_by(ImpactArea.id.desc())
    )).scalars().all()
    return {"items": [_area_dict(a) for a in rows]}


@router.post("/projects/{project_id}/impact-areas", status_code=201)
async def create_impact_area(project_id: int, body: ImpactAreaIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    _ensure_project(user, project_id)
    if not body.code_patterns:
        raise HTTPException(status_code=422, detail="至少需要一个代码路径 pattern")
    area = ImpactArea(
        project_id=project_id, name=body.name, description=body.description,
        code_patterns=body.code_patterns, surface_patterns=body.surface_patterns,
        broad=body.broad, enabled=body.enabled, created_by=getattr(user, "id", None),
    )
    db.add(area)
    await db.commit()
    await db.refresh(area)
    await log_audit(db, getattr(user, "id", None), "impact_area.create", {"id": area.id})
    return _area_dict(area)


@router.patch("/impact-areas/{area_id}")
async def update_impact_area(area_id: int, body: ImpactAreaPatch, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    area = await _get_area(db, area_id, user)
    for key, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(area, key, value)
    await db.commit()
    await db.refresh(area)
    return _area_dict(area)


@router.delete("/impact-areas/{area_id}", status_code=204)
async def delete_impact_area(area_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    area = await _get_area(db, area_id, user)
    await db.delete(area)
    await db.commit()


@router.post("/impact/preview")
async def preview_impact(body: PreviewIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    _ensure_project(user, body.project_id)
    return await impact_areas.preview_impact(db, body.project_id, body.changed_files)


@router.post("/impact/run")
async def run_impact(body: RunIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    _ensure_project(user, body.project_id)
    result = await impact_areas.trigger_impact(
        db, project_id=body.project_id, changed_files=body.changed_files,
        environment_id=body.environment_id, user_id=getattr(user, "id", None),
        triggered_by=getattr(user, "username", None),
    )
    await log_audit(db, getattr(user, "id", None), "impact.run", {"batch_id": result.get("batch_id")})
    return result


@router.get("/projects/{project_id}/gitlab-integrations")
async def list_gitlab(project_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    _ensure_project(user, project_id)
    rows = (await db.execute(
        select(GitLabIntegration).where(GitLabIntegration.project_id == project_id)
    )).scalars().all()
    return {"items": [{**_integration_dict(i), "webhook_path": f"/api/integrations/gitlab/{i.id}/webhook"} for i in rows]}


@router.post("/projects/{project_id}/gitlab-integrations", status_code=201)
async def create_gitlab(project_id: int, body: GitLabIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    _ensure_project(user, project_id)
    secret = body.webhook_secret or secrets.token_urlsafe(24)
    row = GitLabIntegration(
        project_id=project_id, name=body.name, gitlab_project=body.gitlab_project,
        branch=body.branch, webhook_secret=secret, environment_id=body.environment_id,
        enabled=body.enabled, created_by=getattr(user, "id", None),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {**_integration_dict(row), "webhook_secret": secret, "webhook_path": f"/api/integrations/gitlab/{row.id}/webhook"}


@router.patch("/gitlab-integrations/{integration_id}")
async def update_gitlab(integration_id: int, body: GitLabPatch, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    row = await _get_integration(db, integration_id, user)
    for key, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(row, key, value)
    await db.commit()
    await db.refresh(row)
    return _integration_dict(row)


@router.delete("/gitlab-integrations/{integration_id}", status_code=204)
async def delete_gitlab(integration_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    row = await _get_integration(db, integration_id, user)
    await db.delete(row)
    await db.commit()


@router.post("/gitlab-integrations/{integration_id}/trigger")
async def manual_trigger(integration_id: int, body: GitLabTriggerIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    row = await _get_integration(db, integration_id, user)
    return await impact_areas.trigger_impact(
        db, project_id=row.project_id, changed_files=body.changed_files,
        environment_id=row.environment_id, user_id=getattr(user, "id", None),
        triggered_by=getattr(user, "username", None),
    )


@router.post("/integrations/gitlab/{integration_id}/webhook")
async def gitlab_webhook(integration_id: int, request: Request, db: AsyncSession = Depends(get_async_db)):
    row = await _get_integration(db, integration_id)
    token = request.headers.get("X-Gitlab-Token") or ""
    if not token or not secrets.compare_digest(token, row.webhook_secret or ""):
        raise HTTPException(status_code=401, detail="webhook token 无效")
    if not row.enabled:
        raise HTTPException(status_code=409, detail="集成已停用")
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="请求体不是合法 JSON")
    branch = row.branch
    if branch and payload.get("ref") and not str(payload.get("ref")).endswith(f"/{branch}"):
        return {"skipped": True, "reason": "branch_mismatch"}
    result = await impact_areas.handle_gitlab_push(db, row, payload or {})
    return result
