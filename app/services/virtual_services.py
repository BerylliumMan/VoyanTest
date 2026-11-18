"""069：服务虚拟化 URL 重写。"""
from __future__ import annotations

import copy

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db_models


def _apply_url(url: str, rewrites: list[dict]) -> str:
    if not url:
        return url
    for rw in rewrites:
        match = rw.get("match_prefix") or ""
        target = rw.get("target_prefix") or ""
        if match and target and url.startswith(match):
            return target.rstrip("/") + url[len(match):]
    return url


def apply_url_rewrites(api_spec: dict | None, rewrites: list[dict] | None) -> dict | None:
    """对 api_spec 内所有 request.url 做前缀重写（返回新对象，不修改原 spec）。"""
    if not api_spec or not rewrites:
        return api_spec
    rewrites = sorted(rewrites, key=lambda r: len(r.get("match_prefix") or ""), reverse=True)
    spec = copy.deepcopy(api_spec)
    for step in spec.get("steps") or []:
        req = step.get("request") if isinstance(step, dict) else None
        if isinstance(req, dict) and req.get("url"):
            req["url"] = _apply_url(str(req["url"]), rewrites)
    return spec


async def resolve_rewrites(
    db: AsyncSession, *, project_id: int, environment_id: int | None
) -> list[dict]:
    """返回当前批次可用的重写规则（长前缀优先）。

    服务绑定环境时只在该环境生效；未绑定环境则对所有环境生效。
    """
    rows = await db.execute(
        select(db_models.VirtualService).where(
            db_models.VirtualService.project_id == project_id,
            db_models.VirtualService.enabled.is_(True),
        )
    )
    result = []
    for svc in rows.scalars().all():
        if svc.environment_id and svc.environment_id != environment_id:
            continue
        result.append(
            {
                "id": svc.id,
                "name": svc.name,
                "match_prefix": svc.match_prefix,
                "target_prefix": svc.target_prefix,
            }
        )
    result.sort(key=lambda x: len(x["match_prefix"]), reverse=True)
    return result


async def list_services(db: AsyncSession, project_id: int) -> list:
    rows = await db.execute(
        select(db_models.VirtualService)
        .where(db_models.VirtualService.project_id == project_id)
        .order_by(db_models.VirtualService.id.desc())
    )
    return list(rows.scalars().all())


def service_dict(svc) -> dict:
    return {
        "id": svc.id,
        "project_id": svc.project_id,
        "name": svc.name,
        "match_prefix": svc.match_prefix,
        "target_prefix": svc.target_prefix,
        "environment_id": svc.environment_id,
        "enabled": bool(svc.enabled),
        "description": svc.description,
        "created_at": svc.created_at.isoformat() if svc.created_at else None,
    }


async def create_service(db: AsyncSession, user, project_id: int, data: dict):
    match = (data.get("match_prefix") or "").strip()
    target = (data.get("target_prefix") or "").strip()
    if not match or not target:
        raise HTTPException(status_code=400, detail="match_prefix 与 target_prefix 不能为空")
    if not match.startswith(("http://", "https://")) or not target.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="前缀必须是 http(s) URL")
    svc = db_models.VirtualService(
        project_id=project_id,
        name=(data.get("name") or "").strip() or match,
        match_prefix=match,
        target_prefix=target,
        environment_id=data.get("environment_id"),
        enabled=bool(data.get("enabled", True)),
        description=data.get("description"),
        created_by=getattr(user, "id", None),
    )
    db.add(svc)
    await db.commit()
    await db.refresh(svc)
    return svc


async def update_service(db: AsyncSession, service_id: int, data: dict):
    svc = await db.get(db_models.VirtualService, service_id)
    if svc is None:
        raise HTTPException(status_code=404, detail="虚拟服务不存在")
    for key in ("name", "match_prefix", "target_prefix", "environment_id", "description", "enabled"):
        if key in data and data[key] is not None:
            setattr(svc, key, data[key])
    await db.commit()
    await db.refresh(svc)
    return svc


async def delete_service(db: AsyncSession, service_id: int) -> None:
    svc = await db.get(db_models.VirtualService, service_id)
    if svc is None:
        raise HTTPException(status_code=404, detail="虚拟服务不存在")
    await db.delete(svc)
    await db.commit()
