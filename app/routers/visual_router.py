"""054 视觉回归 API：基线建立/查询、运行差异查询。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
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
