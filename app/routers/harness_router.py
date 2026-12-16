"""083 Harness 执行内核 REST：创建运行、查询状态、轨迹与恢复。

.. deprecated:: 094
   旧 Harness（``core.harness``）REST 入口。092 起前端已切到 ``/api/agent-harness``，
   本路由前端无入口，仅旧契约测试与报告审批兼容在用；094 仅标注弃用，不删除。
   处置清单见 ``docs/重构评估与P0方案.md`` 第 6 节；删除计划在 P1（先迁移审批存储与
   orchestrator 的 harness 图执行模式）。
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import get_current_user, get_user_project_filter
from app.config import get_settings
from app.database import get_async_db
from app.models.auth import User
from app.models.project import Environment
from app.models.testcase import TestCase
from core.harness import approval as harness_approval
from core.harness.context import RunContext, new_run_id
from core.harness.graph import compile_case_steps, load_checkpoint
from core.harness.runner import HarnessRunner
from core.harness.store import HarnessRunState, add_run, get_run, list_runs
from core.harness.tools import TOOL_SPECS

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["harness"])


class HarnessApprovalIn(BaseModel):
    approved: bool
    comment: str = ""


class HarnessRunIn(BaseModel):
    case_id: int
    environment_id: Optional[int] = None
    headless: Optional[bool] = None
    max_steps: Optional[int] = None


def _load_case_steps(case: TestCase) -> list[dict]:
    steps = []
    for idx, step in enumerate(sorted(case.steps, key=lambda s: s.step_order or 0), start=1):
        structured = step.structured_step or {}
        if isinstance(structured, str):
            try:
                structured = json.loads(structured)
            except json.JSONDecodeError:
                structured = {}
        steps.append({
            "order": idx,
            "description": step.description or structured.get("action") or "",
            "expected_result": step.parsed_result or "",
            "structured_step": structured,
            "action": structured.get("action"),
            "target_name": structured.get("target_name"),
            "selector": structured.get("selector"),
        })
    return steps


async def _load_case(db: AsyncSession, user: User, case_id: int) -> TestCase:
    case = (await db.execute(
        select(TestCase).where(TestCase.id == case_id).options(selectinload(TestCase.steps))
    )).scalar_one_or_none()
    if case is None:
        raise HTTPException(404, "用例不存在")
    allowed = get_user_project_filter(user)
    if allowed is not None and case.project_id not in allowed:
        raise HTTPException(404, "用例不存在")
    return case


async def _load_environment(db: AsyncSession, project_id: int, environment_id: Optional[int]) -> Optional[Environment]:
    if not environment_id:
        stmt = select(Environment).where(Environment.project_id == project_id)
        rows = (await db.execute(stmt.order_by(Environment.is_default.desc(), Environment.id))).scalars().all()
        return rows[0] if rows else None
    env = await db.get(Environment, environment_id)
    if env is None or env.project_id != project_id:
        raise HTTPException(404, "环境不存在")
    return env


def _artifacts_dir(run_id: str) -> Path:
    settings = get_settings()
    return Path(settings.harness_artifact_dir) / run_id


def _state_payload(state: HarnessRunState) -> dict:
    ctx = state.context
    req = harness_approval.get_request(ctx.run_id)
    return {
        "run_id": ctx.run_id,
        "case_id": ctx.case_id,
        "case_name": ctx.case_name,
        "project_id": ctx.project_id,
        "environment_id": ctx.environment_id,
        "base_url": ctx.base_url,
        "status": ctx.status,
        "error": ctx.error,
        "cursor": ctx.cursor,
        "steps_done": ctx.steps_done,
        "steps_total": ctx.steps_total,
        "created_at": ctx.created_at,
        "started_at": ctx.started_at,
        "finished_at": ctx.finished_at,
        "artifacts_dir": ctx.artifacts_dir,
        "nodes": [n.to_dict() for n in state.graph.nodes],
        "approval": req.to_dict() if req is not None else None,
    }


async def _execute(state: HarnessRunState, *, resume: bool) -> None:
    runner = HarnessRunner(state.context, state.graph)
    state.runner = runner
    try:
        await runner.run(resume=resume)
    except Exception as exc:  # noqa: BLE001
        logger.exception("harness 运行异常 run_id=%s", state.context.run_id)
        state.error = str(exc)
        state.context.status = "FAILED"
        state.context.error = str(exc)


def _check_owner(state: HarnessRunState, user: User) -> None:
    if user.role != "admin" and state.context.user_id != user.id:
        raise HTTPException(404, "运行不存在")


@router.post("/harness/runs")
async def create_harness_run(
    payload: HarnessRunIn,
    db: AsyncSession = Depends(get_async_db),
    user: User = Depends(get_current_user),
):
    settings = get_settings()
    if not settings.harness_enabled:
        raise HTTPException(503, "Harness 执行未启用")
    case = await _load_case(db, user, payload.case_id)
    env = await _load_environment(db, case.project_id, payload.environment_id)
    steps = _load_case_steps(case)
    if not steps:
        raise HTTPException(400, "用例没有可执行步骤")
    graph = compile_case_steps(steps)
    run_id = new_run_id()
    artifacts = _artifacts_dir(run_id)
    artifacts.mkdir(parents=True, exist_ok=True)
    context = RunContext(
        run_id=run_id,
        case_id=case.id,
        case_name=case.name,
        project_id=case.project_id,
        user_id=user.id,
        environment_id=(env.id if env else None),
        base_url=(env.base_url if env else "") or "",
        browser=((env.browser if env else None) or "chromium"),
        headless=(payload.headless if payload.headless is not None else ((env.headless if env else True) if env else True)),
        cookies=((env.cookies if env else []) or []),
        max_steps=(payload.max_steps or settings.harness_max_steps),
        timeout_s=settings.harness_timeout_s,
        artifacts_dir=str(artifacts),
        steps_total=len(graph),
    )
    state = add_run(HarnessRunState(context=context, graph=graph))
    state.task = asyncio.create_task(_execute(state, resume=False))
    return _state_payload(state)


@router.get("/harness/runs")
async def list_harness_runs(
    project_id: Optional[int] = None,
    user: User = Depends(get_current_user),
):
    allowed = get_user_project_filter(user)
    states = list_runs(project_id)
    if allowed is not None:
        states = [s for s in states if s.context.project_id in allowed]
    return {"items": [_state_payload(s) for s in states]}


@router.get("/harness/runs/{run_id}")
async def get_harness_run(run_id: str, user: User = Depends(get_current_user)):
    state = get_run(run_id)
    if state is None:
        raise HTTPException(404, "运行不存在")
    _check_owner(state, user)
    return _state_payload(state)


@router.get("/harness/runs/{run_id}/trace")
async def get_harness_trace(run_id: str, limit: int = 500, user: User = Depends(get_current_user)):
    state = get_run(run_id)
    if state is None:
        raise HTTPException(404, "运行不存在")
    _check_owner(state, user)
    if state.runner is not None:
        return {"events": state.runner.trace.read_all(limit=limit)}
    path = Path(state.context.artifacts_dir) / "trace.jsonl"
    events = []
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        events.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
    return {"events": events[-limit:]}


@router.post("/harness/runs/{run_id}/stop")
async def stop_harness_run(run_id: str, user: User = Depends(get_current_user)):
    state = get_run(run_id)
    if state is None:
        raise HTTPException(404, "运行不存在")
    _check_owner(state, user)
    state.runner and state.runner.stop()
    state.context.status = "STOPPING"
    return {"ok": True}


@router.post("/harness/runs/{run_id}/resume")
async def resume_harness_run(run_id: str, user: User = Depends(get_current_user)):
    state = get_run(run_id)
    if state is None:
        raise HTTPException(404, "运行不存在")
    _check_owner(state, user)
    if state.context.status not in {"FAILED", "STOPPED", "PENDING"}:
        raise HTTPException(409, f"当前状态不可恢复: {state.context.status}")
    loaded = load_checkpoint(state.context.artifacts_dir)
    if loaded is None:
        raise HTTPException(400, "没有可恢复的检查点")
    context, graph = loaded
    if context.user_id != state.context.user_id:
        raise HTTPException(400, "检查点归属不一致")
    graph.reset_running()
    state.context, state.graph = context, graph
    state.context.status = "PENDING"
    state.context.error = None
    if state.task and not state.task.done():
        raise HTTPException(409, "运行仍在执行")
    state.task = asyncio.create_task(_execute(state, resume=True))
    return _state_payload(state)


@router.get("/harness/approvals")
async def list_harness_approvals(user: User = Depends(get_current_user)):
    allowed = get_user_project_filter(user)
    items = []
    for req in harness_approval.pending_requests():
        if allowed is not None and req.project_id not in allowed:
            continue
        items.append(req.to_dict())
    return {"items": items}


@router.get("/harness/runs/{run_id}/approval")
async def get_harness_approval(run_id: str, user: User = Depends(get_current_user)):
    state = get_run(run_id)
    req = harness_approval.get_request(run_id)
    if req is None:
        raise HTTPException(404, "没有审批请求")
    if state is not None:
        _check_owner(state, user)
    else:
        allowed = get_user_project_filter(user)
        if allowed is not None and req.project_id not in allowed:
            raise HTTPException(404, "运行不存在")
    return req.to_dict()


@router.post("/harness/runs/{run_id}/approve")
async def approve_harness_run(run_id: str, payload: HarnessApprovalIn,
                              user: User = Depends(get_current_user)):
    state = get_run(run_id)
    req = harness_approval.get_request(run_id)
    if req is None:
        raise HTTPException(404, "没有审批请求")
    if state is not None:
        _check_owner(state, user)
    else:
        allowed = get_user_project_filter(user)
        if allowed is not None and req.project_id not in allowed:
            raise HTTPException(404, "运行不存在")
    if req.status != "pending":
        raise HTTPException(409, f"审批已结束: {req.status}")
    result = harness_approval.decide(
        run_id, approved=payload.approved, user_id=user.id, comment=payload.comment,
    )
    return result.to_dict() if result is not None else {"status": "unknown"}


@router.get("/harness/tools")
async def harness_tools(_: User = Depends(get_current_user)):
    return {"items": [{"name": s.name, "description": s.description,
                       "category": s.category, "mutates": s.mutates}
                      for s in TOOL_SPECS.values()]}
