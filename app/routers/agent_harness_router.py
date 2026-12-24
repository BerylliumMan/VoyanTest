"""092 Agent Harness API。"""

from __future__ import annotations

import logging
import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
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
    surface: str = "tasks"
    context: Optional[dict] = None


class MessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=20000)


class DecisionRequest(BaseModel):
    approved: bool
    comment: str = ""


class CreateTeamRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=20000)
    project_id: Optional[int] = None
    title: str = ""
    profile_name: Optional[str] = "test-engineer"
    max_parallel: int = 2
    auto_start: bool = True


class SolidifyRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


class KnowledgeRequest(BaseModel):
    project_id: Optional[int] = None
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=8000)
    tags: str = ""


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
        surface=body.surface,
        context=body.context,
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
    surface: Optional[str] = None,
    limit: int = 50,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    return {"items": await svc.list_sessions(db, user, project_id=project_id, status=status, surface=surface, limit=limit)}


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


# ── 097：多 Agent 协作 ──────────────────────────────────────────────


@router.post("/harness/teams")
async def create_team(
    body: CreateTeamRequest,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_teams as team_svc

    data = await team_svc.create_team(
        db,
        user,
        goal=body.goal,
        project_id=body.project_id,
        title=body.title,
        profile_name=body.profile_name,
        max_parallel=body.max_parallel,
    )
    await team_svc.append_team_event(
        db, data["id"], "team_created",
        {"goal": body.goal[:2000], "max_parallel": data.get("max_parallel")},
        summary="创建协作任务",
    )
    if body.auto_start:
        from core.agent_harness.team import spawn_team

        spawn_team(data["id"])
    return await team_svc.get_team_detail(db, data["id"], user)


@router.get("/harness/teams")
async def list_teams(
    project_id: Optional[int] = None,
    status: Optional[str] = None,
    limit: int = 50,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_teams as team_svc

    return {"items": await team_svc.list_teams(db, user, project_id=project_id, status=status, limit=limit)}


@router.get("/harness/teams/{team_id}")
async def get_team(
    team_id: str,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_teams as team_svc

    return await team_svc.get_team_detail(db, team_id, user)


@router.get("/harness/teams/{team_id}/events")
async def list_team_events(
    team_id: str,
    after_seq: int = 0,
    limit: int = 200,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_teams as team_svc

    await team_svc.get_team_row(db, team_id, user)
    return {"items": await team_svc.list_team_events(db, team_id, after_seq=after_seq, limit=limit)}


@router.post("/harness/teams/{team_id}/cancel")
async def cancel_team(
    team_id: str,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_teams as team_svc

    return await team_svc.cancel_team(db, team_id, user)


# ── 097：会话固化、报告与只读分享 ────────────────────────────────────


@router.post("/harness/sessions/{session_id}/solidify")
async def solidify_session(
    session_id: str,
    body: Optional[SolidifyRequest] = None,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import agent_harness as harness_svc
    from app.services import harness_solidify

    await harness_svc.get_session_row(db, session_id, user)
    body = body or SolidifyRequest()
    data = await harness_solidify.create_case_from_session(
        db, user, session_id, name=body.name, description=body.description
    )
    await harness_svc.append_event(
        db, session_id, "session_solidified",
        {"case_id": data.get("case_id"), "case_name": data.get("case_name"), "step_count": data.get("step_count")},
        summary=f"固化为用例 #{data.get('case_id')}（{data.get('step_count')} 步）",
    )
    return data


async def _report_response(context: dict, format_: str, filename: str):
    from app.services import harness_report as report_svc

    if (format_ or "html").lower() == "pdf":
        content = report_svc.generate_pdf(context)
        return Response(
            content=content,
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{filename}.pdf"'},
        )
    return HTMLResponse(content=report_svc.render_report_html(context))


@router.get("/harness/sessions/{session_id}/report")
async def session_report(
    session_id: str,
    format: str = "html",
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_report as report_svc

    context = await report_svc.build_session_context(db, session_id, user=user)
    return await _report_response(context, format, f"harness-session-{session_id[:8]}")


@router.get("/harness/teams/{team_id}/report")
async def team_report(
    team_id: str,
    format: str = "html",
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_report as report_svc

    context = await report_svc.build_team_context(db, team_id, user=user)
    return await _report_response(context, format, f"harness-team-{team_id[:8]}")


@router.post("/harness/sessions/{session_id}/share")
async def share_session(
    session_id: str,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_report as report_svc

    row = await svc.get_session_row(db, session_id, user)
    token = await report_svc.get_or_create_share_token(db, session=row)
    return {"token": token, "url": f"/api/harness/share/{token}", "pdf_url": f"/api/harness/share/{token}/pdf"}


@router.post("/harness/teams/{team_id}/share")
async def share_team(
    team_id: str,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_report as report_svc
    from app.services import harness_teams as team_svc

    row = await team_svc.get_team_row(db, team_id, user)
    token = await report_svc.get_or_create_share_token(db, team=row)
    return {"token": token, "url": f"/api/harness/share/{token}", "pdf_url": f"/api/harness/share/{token}/pdf"}


async def _share_context(db, token: str):
    from app.db_models import AgentSession, HarnessTeam
    from app.db_models import RunBatch

    from app.services import harness_report as report_svc

    token = (token or "").strip()
    if not token:
        raise HTTPException(status_code=404, detail="分享链接不存在")
    team = (await db.execute(select(HarnessTeam).where(HarnessTeam.share_token == token))).scalars().first()
    if team is not None:
        return await report_svc.build_team_context(db, team.id, user=None)
    session = (await db.execute(select(AgentSession).where(AgentSession.share_token == token))).scalars().first()
    if session is not None:
        return await report_svc.build_session_context(db, session.id, user=None)
    batch = (await db.execute(select(RunBatch).where(RunBatch.share_token == token))).scalars().first()
    if batch is not None:
        return await report_svc.build_batch_context(db, batch.id, user=None)
    raise HTTPException(status_code=404, detail="分享链接不存在或已失效")


@router.get("/harness/share/{token}")
async def public_share(token: str, db: AsyncSession = Depends(get_async_db)):
    from app.services import harness_report as report_svc

    context = await _share_context(db, token)
    return HTMLResponse(content=report_svc.render_report_html(context))


@router.get("/harness/share/{token}/pdf")
async def public_share_pdf(token: str, db: AsyncSession = Depends(get_async_db)):
    from app.services import harness_report as report_svc

    context = await _share_context(db, token)
    content = report_svc.generate_pdf(context)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="harness-report-{token[:8]}.pdf"'},
    )


# ── 097：项目知识库 ─────────────────────────────────────────────────


@router.get("/harness/knowledge")
async def list_knowledge(
    project_id: Optional[int] = None,
    keyword: Optional[str] = None,
    limit: int = 100,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_knowledge as knowledge_svc

    if keyword:
        return {"items": await knowledge_svc.search_knowledge(db, user, project_id=project_id, query=keyword, limit=limit)}
    return {"items": await knowledge_svc.list_knowledge(db, user, project_id=project_id, keyword=keyword, limit=limit)}


@router.post("/harness/knowledge")
async def create_knowledge(
    body: KnowledgeRequest,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_knowledge as knowledge_svc

    return await knowledge_svc.create_knowledge(
        db, user, project_id=body.project_id, title=body.title, content=body.content, tags=body.tags
    )


@router.delete("/harness/knowledge/{knowledge_id}")
async def delete_knowledge(
    knowledge_id: int,
    db: AsyncSession = Depends(get_async_db),
    user=Depends(get_current_user),
):
    from app.services import harness_knowledge as knowledge_svc

    return await knowledge_svc.delete_knowledge(db, user, knowledge_id)
