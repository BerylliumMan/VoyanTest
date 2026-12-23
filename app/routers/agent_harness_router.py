"""092 Agent Harness API。"""

from __future__ import annotations

import logging
import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_async_db
from app.services import agent_harness as svc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["Agent Harness"])


class CreateSessionRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=20000)
    project_id: Optional[int] = None
    profile_id: Optional[int] = None
    profile_name: Optional[str] = None
    title: str = ""
    auto_start: bool = True


class MessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=20000)


class DecisionRequest(BaseModel):
    approved: bool
    comment: str = ""


@router.get("/agent/profiles")
async def list_profiles(db: AsyncSession = Depends(get_async_db), user=Depends(get_current_user)):
    return {"items": await svc.list_profiles(db, user)}


@router.post("/agent/sessions")
async def create_session(
    body: CreateSessionRequest,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    data = await svc.create_session(
        db,
        user,
        goal=body.goal,
        project_id=body.project_id,
        profile_id=body.profile_id,
        profile_name=body.profile_name,
        title=body.title,
    )
    await svc.append_event(db, data["id"], "session_created", {"goal": body.goal[:2000]}, summary="会话创建")
    if body.auto_start:
        from core.agent_harness.runner import spawn_session

        spawn_session(data["id"])
        data["status"] = "queued"
    return data


@router.get("/agent/sessions")
async def list_sessions(
    project_id: Optional[int] = None,
    status: Optional[str] = None,
    limit: int = 50,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    return {"items": await svc.list_sessions(db, user, project_id=project_id, status=status, limit=limit)}


@router.get("/agent/sessions/{session_id}")
async def get_session(
    session_id: str,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    return await svc.get_session_detail(db, session_id, user)


@router.post("/agent/sessions/{session_id}/messages")
async def add_message(
    session_id: str,
    body: MessageRequest,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    return await svc.add_message(db, session_id, user, body.content)


@router.get("/agent/sessions/{session_id}/events")
async def list_events(
    session_id: str,
    after_seq: int = 0,
    limit: int = 200,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    await svc.get_session_row(db, session_id, user)
    return {"items": await svc.list_events(db, session_id, after_seq=after_seq, limit=limit)}


@router.get("/agent/sessions/{session_id}/artifacts")
async def list_artifacts(
    session_id: str,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    await svc.get_session_row(db, session_id, user)
    return {"items": await svc.list_artifacts(db, session_id)}


@router.get("/agent/sessions/{session_id}/artifacts/{artifact_id}/file")
async def download_artifact(
    session_id: str,
    artifact_id: int,
    inline: bool = False,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    await svc.get_session_row(db, session_id, user)
    row = await svc.get_artifact(db, session_id, artifact_id)
    path = row.path
    if not path or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="产物文件不存在")
    return FileResponse(
        path,
        filename=row.name,
        content_disposition_type="inline" if inline else "attachment",
    )


async def _control(db, session_id: str, user, action: str) -> dict:
    row = await svc.get_session_row(db, session_id, user)
    if action == "pause":
        if not await svc.transition_status(db, session_id, ("running",), "paused"):
            raise HTTPException(status_code=409, detail="只有 running 会话可以暂停")
        await svc.append_event(db, session_id, "session_paused", {}, summary="用户暂停")
        return {"id": session_id, "status": "paused"}
    if action == "resume":
        if row.status == "paused":
            if not await svc.transition_status(db, session_id, ("paused",), "running"):
                raise HTTPException(status_code=409, detail="会话状态已变化，请刷新后重试")
            await svc.append_event(db, session_id, "session_resumed", {}, summary="用户恢复")
            return {"id": session_id, "status": "running"}
        if row.status == "interrupted":
            # 093：只有抢占 interrupted→queued 成功的请求才 spawn，防双 loop
            if not await svc.mark_resumed(db, session_id):
                raise HTTPException(status_code=409, detail="会话状态已变化，请刷新后重试")
            await svc.append_event(db, session_id, "session_resumed", {"mode": "resume_interrupted"}, summary="恢复中断会话")
            from core.agent_harness.runner import spawn_session

            spawn_session(session_id)
            return {"id": session_id, "status": "queued"}
        raise HTTPException(status_code=409, detail="当前状态不可恢复")
    if action == "stop":
        if row.status in svc.TERMINAL_STATUSES:
            return {"id": session_id, "status": row.status}
        non_terminal = tuple(s for s in svc.SESSION_STATUSES if s not in svc.TERMINAL_STATUSES)
        if not await svc.transition_status(db, session_id, non_terminal, "cancelled"):
            refreshed = await svc.get_session_row(db, session_id, user)
            return {"id": session_id, "status": refreshed.status}
        await svc.append_event(db, session_id, "session_stopped", {}, summary="用户停止")
        for approval in await svc.list_approvals(db, session_id, status="pending", limit=50):
            try:
                await svc.decide_approval(db, approval["id"], user, approved=False, comment="会话已停止")
            except Exception:  # noqa: BLE001
                logger.warning("停止会话时拒绝审批失败 approval=%s", approval.get("id"), exc_info=True)
        return {"id": session_id, "status": "cancelled"}
    raise HTTPException(status_code=400, detail=f"未知操作: {action}")


@router.post("/agent/sessions/{session_id}/pause")
async def pause_session(session_id: str, db: AsyncSession = Depends(get_async_db), user=Depends(get_current_user)):
    return await _control(db, session_id, user, "pause")


@router.post("/agent/sessions/{session_id}/resume")
async def resume_session(session_id: str, db: AsyncSession = Depends(get_async_db), user=Depends(get_current_user)):
    return await _control(db, session_id, user, "resume")


@router.post("/agent/sessions/{session_id}/stop")
async def stop_session(session_id: str, db: AsyncSession = Depends(get_async_db), user=Depends(get_current_user)):
    return await _control(db, session_id, user, "stop")


@router.get("/agent/approvals")
async def list_approvals(
    status: str = "pending",
    session_id: Optional[str] = None,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    if session_id:
        await svc.get_session_row(db, session_id, user)
    return {"items": await svc.list_approvals(db, session_id, status=status or None, user=user)}


@router.post("/agent/approvals/{approval_id}/decision")
async def decide_approval(
    approval_id: int,
    body: DecisionRequest,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    row = await svc.get_approval(db, approval_id)
    await svc.get_session_row(db, row.session_id, user)
    data = await svc.decide_approval(db, approval_id, user, approved=body.approved, comment=body.comment)
    await svc.append_event(
        db,
        row.session_id,
        "approval_decided",
        {"approval_id": approval_id, "approved": body.approved, "comment": body.comment[:500]},
        summary=("审批通过" if body.approved else "审批拒绝") + f"：{row.tool_name}",
    )
    return data
