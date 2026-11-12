"""054 视觉回归 API：基线建立/查询、运行差异查询。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db_models
from app.auth import get_current_user, get_user_project_filter
from app.database import get_async_db
from app.services import visual_regression as svc

router = APIRouter(prefix="/api/visual", tags=["视觉回归"])


class BaselineRequest(BaseModel):
    run_id: Optional[int] = None


class ThresholdRequest(BaseModel):
    threshold: Optional[float] = None


def _check_project_access(user, project_id: int):
    allowed = get_user_project_filter(user)
    if allowed is not None and project_id not in allowed:
        raise HTTPException(status_code=403, detail="无权访问该项目")


async def _get_case(db: AsyncSession, case_id: int):
    case = (await db.execute(select(db_models.TestCase).where(db_models.TestCase.id == case_id))).scalar_one_or_none()
    if case is None:
        raise HTTPException(status_code=404, detail="用例不存在")
    return case


@router.get("/cases/{case_id}/baseline")
async def get_baseline(case_id: int, db: AsyncSession = Depends(get_async_db),
                       user=Depends(get_current_user)):
    case = await _get_case(db, case_id)
    _check_project_access(user, case.project_id)
    row = await svc.get_baseline(db, case_id)
    if row is None:
        raise HTTPException(status_code=404, detail="尚未建立视觉基线")
    return {"baseline_id": row.id, "case_id": case_id, "image_path": row.image_path,
            "width": row.width, "height": row.height, "updated_at": row.updated_at}


@router.post("/cases/{case_id}/baseline")
async def create_baseline(case_id: int, req: BaselineRequest, db: AsyncSession = Depends(get_async_db),
                          user=Depends(get_current_user)):
    case = await _get_case(db, case_id)
    _check_project_access(user, case.project_id)
    try:
        return await svc.establish_baseline(
            db, case_id=case_id, project_id=case.project_id,
            run_id=req.run_id, user_id=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/runs/{run_id}")
async def get_run_visual(run_id: int, db: AsyncSession = Depends(get_async_db),
                         user=Depends(get_current_user)):
    run = (await db.execute(select(db_models.TestRun).where(db_models.TestRun.id == run_id))).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    if run.case_id:
        case = await _get_case(db, run.case_id)
        _check_project_access(user, case.project_id)
    return {"run_id": run_id, "visual_diff": run.visual_diff}


@router.get("/runs/{run_id}/diff")
async def get_run_diff(run_id: int, db: AsyncSession = Depends(get_async_db),
                       user=Depends(get_current_user)):
    run = (await db.execute(select(db_models.TestRun).where(db_models.TestRun.id == run_id))).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    if run.case_id:
        case = await _get_case(db, run.case_id)
        _check_project_access(user, case.project_id)
    diff = run.visual_diff or {}
    path = svc.resolve_image(diff.get("diff_image_path"))
    if path is None:
        raise HTTPException(status_code=404, detail="该运行没有视觉差异图")
    return FileResponse(str(path), media_type="image/png")


@router.get("/baselines")
async def list_baselines(project_id: int, db: AsyncSession = Depends(get_async_db),
                         user=Depends(get_current_user)):
    _check_project_access(user, project_id)
    rows = (await db.execute(
        select(db_models.VisualBaseline, db_models.TestCase.name)
        .join(db_models.TestCase, db_models.TestCase.id == db_models.VisualBaseline.case_id)
        .where(db_models.VisualBaseline.project_id == project_id)
        .order_by(db_models.VisualBaseline.id.desc())
    )).all()
    return {"items": [
        {"id": row.id, "case_id": row.case_id, "case_name": name,
         "project_id": row.project_id,
         "image_url": f"/api/visual/baselines/{row.id}/image",
         "width": row.width, "height": row.height,
         "created_at": row.created_at}
        for row, name in rows
    ]}


async def _get_baseline_for_user(db, baseline_id: int, user):
    row = (await db.execute(select(db_models.VisualBaseline).where(
        db_models.VisualBaseline.id == baseline_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="视觉基线不存在")
    _check_project_access(user, row.project_id)
    return row


@router.get("/baselines/{baseline_id}/image")
async def get_baseline_image(baseline_id: int, db: AsyncSession = Depends(get_async_db),
                             user=Depends(get_current_user)):
    row = await _get_baseline_for_user(db, baseline_id, user)
    path = svc.resolve_image(row.image_path)
    if path is None:
        raise HTTPException(status_code=404, detail="基线图片不存在")
    return FileResponse(str(path), media_type="image/png")


@router.delete("/baselines/{baseline_id}", status_code=204)
async def delete_baseline(baseline_id: int, db: AsyncSession = Depends(get_async_db),
                          user=Depends(get_current_user)):
    row = await _get_baseline_for_user(db, baseline_id, user)
    path = svc.resolve_image(row.image_path)
    await db.delete(row)
    await db.commit()
    if path is not None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    return None


@router.put("/projects/{project_id}/threshold")
async def set_project_threshold(project_id: int, req: ThresholdRequest,
                                db: AsyncSession = Depends(get_async_db),
                                user=Depends(get_current_user)):
    _check_project_access(user, project_id)
    project = await db.get(db_models.Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    if req.threshold is not None:
        value = float(req.threshold)
        if not (0.0001 <= value <= 1):
            raise HTTPException(status_code=422, detail="threshold 必须在 0.0001–1 之间")
        project.visual_diff_threshold = value
    else:
        project.visual_diff_threshold = None
    await db.commit()
    return {"project_id": project_id, "visual_diff_threshold": project.visual_diff_threshold}
