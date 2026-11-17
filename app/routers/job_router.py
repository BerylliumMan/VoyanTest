"""065：队列任务查询。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.db_models import QueuedJob
from app.database import get_async_db

router = APIRouter(prefix="/api", tags=["jobs"])


@router.get("/jobs/{job_id}")
async def get_job(
    job_id: int,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    job = await db.get(QueuedJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job.created_by is not None and job.created_by != user.id and getattr(user, "role", "") != "admin":
        raise HTTPException(status_code=404, detail="任务不存在")
    return {
        "id": job.id,
        "kind": job.kind,
        "status": job.status,
        "result": job.result,
        "error": job.error,
        "attempts": job.attempts,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }
