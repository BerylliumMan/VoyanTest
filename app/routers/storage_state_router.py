"""075：项目登录态池（storage_state）接口。"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user, get_user_project_filter, log_audit
from app.database import get_async_db
from app.services import storage_states

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["登录态池"])


def _ensure_project(user: Any, project_id: int) -> None:
    allowed = get_user_project_filter(user)
    if allowed is not None and int(project_id) not in allowed:
        raise HTTPException(status_code=403, detail="无权访问该项目")


class StorageStateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    environment_id: int | None = None
    data: dict | None = None


@router.get("/projects/{project_id}/storage-states")
async def list_states(
    project_id: int,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    _ensure_project(user, project_id)
    return {"items": await storage_states.list_states(db, project_id)}


@router.post("/projects/{project_id}/storage-states", status_code=201)
async def create_state(
    project_id: int,
    body: StorageStateIn,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    _ensure_project(user, project_id)
    try:
        row = await storage_states.capture_state(
            db,
            project_id=project_id,
            name=body.name,
            environment_id=body.environment_id,
            data=body.data,
            user_id=getattr(user, "id", None),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.warning("抓取登录态失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=502, detail=f"抓取登录态失败：{str(exc)[:200]}") from exc
    await log_audit(db, getattr(user, "id", None), "storage_state.create", f"project={project_id} id={row['id']}")
    return row


@router.delete("/storage-states/{state_id}")
async def delete_state(
    state_id: int,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    row = await storage_states.get_state(db, state_id)
    if row is None:
        raise HTTPException(status_code=404, detail="登录态不存在")
    _ensure_project(user, int(row.project_id))
    await storage_states.delete_state(db, state_id)
    return {"deleted": True}
