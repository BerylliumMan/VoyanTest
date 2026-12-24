"""098 Harness 原生工作台 REST API。

统一前缀 `/api/harness`：总览、洞察、变更记录、报告/分析/分享、设置、
执行资源与管理员 Profile 编辑。原 092/097 的 `/api/agent/*`、
`/api/harness/teams|sessions|knowledge|share` 保持不变。
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_async_db
from app.services import harness_changes, harness_insights, harness_settings
from app.services.access import allowed_project_ids, ensure_project_access

router = APIRouter(prefix="/api/harness", tags=["Harness Native"])


class AnalyzeRequest(BaseModel):
    refresh: bool = True


class SettingsCheckRequest(BaseModel):
    project_id: Optional[int] = None
    use_llm: bool = False


class ShareReportRequest(BaseModel):
    session_id: Optional[str] = Field(default=None, max_length=64)


class ProfileUpdateRequest(BaseModel):
    """管理员手工精确编辑 Profile；仅白名单字段生效。"""

    display_name: Optional[str] = None
    description: Optional[str] = None
    system_prompt: Optional[str] = None
    tool_allowlist: Optional[list[str]] = None
    approval_tools: Optional[list[str]] = None
    max_turns: Optional[int] = None
    max_tool_calls: Optional[int] = None
    timeout_s: Optional[int] = None


@router.get("/overview")
async def get_overview(
    project_id: Optional[int] = Query(default=None, ge=1),
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_overview

    return await harness_overview.overview(db, user, project_id=project_id)


@router.get("/insights")
async def get_insights(
    surface: str = "tasks",
    project_id: Optional[int] = Query(default=None, ge=1),
    refresh: bool = False,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    return await harness_insights.get_page_digest(
        db, project_id=project_id, surface=surface, user=user, refresh=refresh
    )


@router.get("/changes")
async def list_harness_changes(
    entity_type: Optional[str] = None,
    entity_id: Optional[str] = None,
    project_id: Optional[int] = Query(default=None, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    if project_id is not None:
        ensure_project_access(user, project_id)
        project_ids = None
    else:
        project_ids = allowed_project_ids(user)
    items = await harness_changes.list_changes(
        db,
        project_id=project_id,
        project_ids=project_ids,
        entity_type=entity_type,
        entity_id=entity_id,
        limit=limit,
    )
    return {"items": items, "count": len(items)}


@router.get("/reports")
async def list_reports(
    project_id: Optional[int] = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    if project_id is not None:
        ensure_project_access(user, project_id)
    return await harness_insights.report_list(
        db, user, project_id=project_id, page=page, size=size, status=status
    )


@router.get("/reports/{batch_id}")
async def get_report_detail(
    batch_id: int,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    return await harness_insights.report_detail(db, user, batch_id)


@router.post("/reports/{batch_id}/analyze")
async def analyze_report(
    batch_id: int,
    body: AnalyzeRequest | None = None,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    refresh = True if body is None else bool(body.refresh)
    return await harness_insights.analyse_batch(db, batch_id=batch_id, user=user, refresh=refresh)


@router.post("/reports/{batch_id}/share")
async def share_report(
    batch_id: int,
    body: ShareReportRequest | None = None,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    return await harness_insights.share_report(
        db, user, batch_id=batch_id, session_id=(body.session_id if body else None)
    )


@router.get("/settings/overview")
async def get_settings_overview(
    project_id: Optional[int] = Query(default=None, ge=1),
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    return await harness_settings.settings_overview(db, user, project_id=project_id)


@router.post("/settings/check")
async def run_settings_check(
    body: SettingsCheckRequest | None = None,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    payload = body or SettingsCheckRequest()
    return await harness_settings.check_settings(
        db, user, project_id=payload.project_id, use_llm=payload.use_llm
    )


@router.get("/profiles")
async def list_harness_profiles(
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    return await harness_settings.list_profiles_admin(db, user)


@router.put("/profiles/{profile_id}")
async def update_harness_profile(
    profile_id: int,
    body: ProfileUpdateRequest,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    patch: dict[str, Any] = body.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(status_code=422, detail="没有需要更新的字段")
    return await harness_settings.update_profile(db, user, profile_id, patch=patch)


@router.get("/execution/resources")
async def get_execution_resources(
    project_id: Optional[int] = Query(default=None, ge=1),
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_execution

    return await harness_execution.resource_status(db, user, project_id)


@router.get("/assets/health")
async def get_assets_health(
    project_id: int = Query(..., ge=1),
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    """用例资产健康度（与总览同一口径，含未执行用例 ID 供筛选）。"""
    from app.services import harness_assets

    return await harness_assets.case_health(db, project_id, user=user)
