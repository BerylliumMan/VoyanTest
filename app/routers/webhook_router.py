# app/routers/webhook_router.py
"""082 计划 Webhook 通知 API。"""
from __future__ import annotations

import secrets
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user, get_user_project_filter, log_audit
from app.database import get_async_db
from app.models.test_plan import TestPlan
from app.models.webhook import WebhookSubscription
from app.services.webhooks import (
    CHANNELS, DEFAULT_NOTIFY_ON, dispatch_batch_webhooks, send_webhook, sub_dict,
)

router = APIRouter(prefix="/api", tags=["Webhook 通知"])


class WebhookCreate(BaseModel):
    project_id: int
    plan_id: Optional[int] = None
    name: str = Field(min_length=1, max_length=200)
    channel: str = "custom"
    url: str = Field(min_length=1, max_length=2000)
    secret: Optional[str] = Field(default=None, max_length=200)
    notify_on: Optional[list[str]] = None
    at_mobiles: Optional[list[str]] = None
    enabled: bool = True


class WebhookUpdate(BaseModel):
    plan_id: Optional[int] = None
    name: Optional[str] = Field(default=None, max_length=200)
    channel: Optional[str] = None
    url: Optional[str] = Field(default=None, max_length=2000)
    secret: Optional[str] = Field(default=None, max_length=200)
    notify_on: Optional[list[str]] = None
    at_mobiles: Optional[list[str]] = None
    enabled: Optional[bool] = None


def _ensure_project(user: Any, project_id: int) -> None:
    allowed = get_user_project_filter(user)
    if allowed is not None and int(project_id) not in allowed:
        raise HTTPException(status_code=403, detail="无权访问该项目")


def _validate(body: WebhookCreate | WebhookUpdate) -> None:
    if body.channel is not None and body.channel not in CHANNELS:
        raise HTTPException(status_code=422, detail=f"channel 必须是 {sorted(CHANNELS)}")
    if body.url is not None and not str(body.url).startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="url 必须以 http:// 或 https:// 开头")
    if body.notify_on is not None:
        for ev in body.notify_on:
            if ev != "batch_finished":
                raise HTTPException(status_code=422, detail=f"不支持的通知事件: {ev}")


async def _plan_belongs(db: AsyncSession, plan_id: int | None, project_id: int) -> None:
    if plan_id is None:
        return
    plan = await db.get(TestPlan, int(plan_id))
    if plan is None:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    if int(plan.project_id) != int(project_id):
        raise HTTPException(status_code=400, detail="测试计划不属于该项目")


async def _get_or_404(db: AsyncSession, webhook_id: int) -> WebhookSubscription:
    row = await db.get(WebhookSubscription, webhook_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Webhook 不存在")
    return row


@router.get("/projects/{project_id}/webhooks")
async def list_webhooks(project_id: int, db: AsyncSession = Depends(get_async_db),
                        user=Depends(get_current_user)):
    _ensure_project(user, project_id)
    rows = (await db.execute(
        select(WebhookSubscription)
        .where(WebhookSubscription.project_id == project_id)
        .order_by(WebhookSubscription.id.desc())
    )).scalars().all()
    return {"items": [sub_dict(r) for r in rows]}


@router.post("/projects/{project_id}/webhooks", status_code=201)
async def create_webhook(project_id: int, body: WebhookCreate,
                         db: AsyncSession = Depends(get_async_db),
                         user=Depends(get_current_user)):
    _ensure_project(user, project_id)
    _validate(body)
    await _plan_belongs(db, body.plan_id, project_id)
    secret = body.secret or (secrets.token_urlsafe(24) if body.channel in ("dingtalk", "feishu") else None)
    row = WebhookSubscription(
        project_id=project_id, plan_id=body.plan_id, name=body.name,
        channel=body.channel, url=body.url, secret=secret,
        notify_on=body.notify_on or list(DEFAULT_NOTIFY_ON),
        at_mobiles=body.at_mobiles or [], enabled=body.enabled,
        created_by=getattr(user, "id", None),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    await log_audit(db, user.id, "webhook.create", {"webhook_id": row.id, "channel": row.channel})
    data = sub_dict(row)
    if secret:
        data["secret"] = secret
    return data


@router.patch("/webhooks/{webhook_id}")
async def update_webhook(webhook_id: int, body: WebhookUpdate,
                         db: AsyncSession = Depends(get_async_db),
                         user=Depends(get_current_user)):
    row = await _get_or_404(db, webhook_id)
    _ensure_project(user, int(row.project_id))
    _validate(body)
    if body.plan_id is not None:
        await _plan_belongs(db, body.plan_id, int(row.project_id))
    for field in ("plan_id", "name", "channel", "url", "secret", "notify_on", "at_mobiles", "enabled"):
        val = getattr(body, field)
        if val is not None:
            setattr(row, field, val)
    await db.commit()
    await db.refresh(row)
    return sub_dict(row)


@router.delete("/webhooks/{webhook_id}", status_code=204)
async def delete_webhook(webhook_id: int, db: AsyncSession = Depends(get_async_db),
                         user=Depends(get_current_user)):
    row = await _get_or_404(db, webhook_id)
    _ensure_project(user, int(row.project_id))
    await db.delete(row)
    await db.commit()
    return None


@router.post("/webhooks/{webhook_id}/test")
async def test_webhook(webhook_id: int, db: AsyncSession = Depends(get_async_db),
                       user=Depends(get_current_user)):
    row = await _get_or_404(db, webhook_id)
    _ensure_project(user, int(row.project_id))
    plan_name = ""
    if row.plan_id:
        plan = await db.get(TestPlan, int(row.plan_id))
        plan_name = plan.name if plan else ""
    ctx = {
        "event": "batch_finished", "batch_id": 0, "batch_name": "测试发送",
        "plan_id": row.plan_id, "plan_name": plan_name, "status": "passed",
        "total": 1, "passed": 1, "failed": 0, "base_url": "",
    }
    res = await send_webhook(row, ctx)
    row.last_status = "ok" if res.get("ok") else "failed"
    row.last_error = None if res.get("ok") else str(res.get("error") or "")[:2000]
    from app.tz import now as tz_now
    row.last_sent_at = tz_now()
    await db.commit()
    if not res.get("ok"):
        raise HTTPException(status_code=502, detail={"message": "测试发送失败", **res})
    return {"ok": True, "status": res.get("status")}
