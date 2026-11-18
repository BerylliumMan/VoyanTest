"""069：服务虚拟化 API。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_async_db
from app.services import virtual_services as svc
from app.services.data_pools import _ensure_project

router = APIRouter(prefix="/api", tags=["virtual-services"])


class ServiceIn(BaseModel):
    project_id: int
    name: Optional[str] = None
    match_prefix: str = Field(min_length=8, max_length=500)
    target_prefix: str = Field(min_length=8, max_length=500)
    environment_id: Optional[int] = None
    enabled: bool = True
    description: Optional[str] = None


class ServicePatch(BaseModel):
    name: Optional[str] = None
    match_prefix: Optional[str] = None
    target_prefix: Optional[str] = None
    environment_id: Optional[int] = None
    enabled: Optional[bool] = None
    description: Optional[str] = None


@router.get("/projects/{project_id}/virtual-services")
async def list_services(project_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    _ensure_project(user, project_id)
    rows = await svc.list_services(db, project_id)
    return {"items": [svc.service_dict(s) for s in rows]}


@router.post("/projects/{project_id}/virtual-services", status_code=201)
async def create_service(project_id: int, data: ServiceIn, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    _ensure_project(user, project_id)
    s = await svc.create_service(db, user, project_id, data.model_dump())
    return svc.service_dict(s)


@router.get("/virtual-services/{service_id}")
async def get_service(service_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    from app import db_models

    s = await db.get(db_models.VirtualService, service_id)
    if s is None:
        raise HTTPException(status_code=404, detail="虚拟服务不存在")
    _ensure_project(user, s.project_id)
    return svc.service_dict(s)


@router.patch("/virtual-services/{service_id}")
async def update_service(service_id: int, data: ServicePatch, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    from app import db_models

    s = await db.get(db_models.VirtualService, service_id)
    if s is None:
        raise HTTPException(status_code=404, detail="虚拟服务不存在")
    _ensure_project(user, s.project_id)
    updated = await svc.update_service(db, service_id, data.model_dump(exclude_none=True))
    return svc.service_dict(updated)


@router.delete("/virtual-services/{service_id}", status_code=204)
async def delete_service(service_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)):
    from app import db_models

    s = await db.get(db_models.VirtualService, service_id)
    if s is None:
        raise HTTPException(status_code=404, detail="虚拟服务不存在")
    _ensure_project(user, s.project_id)
    await svc.delete_service(db, service_id)
    return None
