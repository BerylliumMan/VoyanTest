"""097 Harness 多 Agent 协作编排：规划 → 并发子会话 → 审阅 → 报告/知识沉淀。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from typing import Any, Awaitable, Callable

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.tz import now as tz_now

logger = logging.getLogger(__name__)

_TEAM_TASKS: set[asyncio.Task] = set()
_JSON_ARRAY_RE = re.compile(r"\[.*\]", re.DOTALL)
_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)

PLAN_SYSTEM = (
    "你是测试协作任务的规划器。把用户目标拆成 2-4 个可并行执行的子任务，每个子任务由一个独立的测试执行 Agent 负责，"
    "审阅与交叉复核由审阅阶段统一完成，不需要单独拆复核/汇总/写报告类子任务。\n"
    "要求：\n"
    "1. 每个子任务聚焦、可独立完成，避免互相依赖；\n"
    "2. 写明需要验证/操作的对象（URL、账号等）、步骤与预期证据；\n"
    "3. 子任务只做真实执行与取证：截图由执行 Agent 用 browser_screenshot 留证，不要要求写文件、改代码或读取其他子任务目录；\n"
    "4. 只输出 JSON：{\"tasks\":[{\"title\":\"短标题\",\"goal\":\"给执行 Agent 的完整目标\"}]}，不要输出其他文字。"
)

REVIEW_HINT = (
    "\n\n你是本次协作任务的审阅者。请基于各子任务的结果做交叉复核，指出遗漏、矛盾与风险。"
    "默认不要调用浏览器工具或重复执行子任务；仅当子任务结果相互矛盾或缺少关键证据时，才做最少补充验证（最多 3 次工具调用）。"
    "判断完成后立即调用 finish，并在 summary 中明确写出评审结论（通过 / 需要人工复核 / 不通过）、依据与待办；不要只输出思考过程。"
)


def _clip(text: str, limit: int) -> str:
    return (text or "").strip()[:limit]


def _fallback_plan(goal: str) -> list[dict]:
    return [
        {"title": "执行测试目标", "goal": f"{goal}\n\n执行并收集可验证的证据（截图/接口结果），给出结论。"},
        {"title": "复核结果与风险", "goal": f"复核目标执行结果，检查遗漏、失败原因与风险，给出可执行的建议。\n\n原始目标：{goal}"},
    ]


def parse_plan(text: str, goal: str, *, max_tasks: int = 4) -> list[dict]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
    candidates: list[Any] = []
    for regex in (_JSON_OBJECT_RE, _JSON_ARRAY_RE):
        match = regex.search(raw)
        if not match:
            continue
        try:
            data = json.loads(match.group(0))
        except Exception:  # noqa: BLE001
            continue
        if isinstance(data, dict) and isinstance(data.get("tasks"), list):
            candidates = data["tasks"]
            break
        if isinstance(data, list):
            candidates = data
            break
    tasks: list[dict] = []
    for item in candidates:
        if not isinstance(item, dict):
            continue
        title = _clip(str(item.get("title") or ""), 80)
        task_goal = _clip(str(item.get("goal") or item.get("objective") or ""), 2000)
        if not task_goal:
            continue
        if not title:
            title = task_goal[:60]
        tasks.append({"title": title, "goal": task_goal})
        if len(tasks) >= max_tasks:
            break
    if len(tasks) < 2:
        return _fallback_plan(goal)
    return tasks


async def _plan_with_llm(goal: str, project_name: str = "") -> list[dict]:
    try:
        from core.agent_harness.llm import ModelGateway

        gateway = ModelGateway()
        resp = await gateway.chat(
            [
                {"role": "system", "content": PLAN_SYSTEM},
                {"role": "user", "content": f"项目：{project_name or '未限定'}\n用户目标：{goal}"},
            ],
            temperature=0.2,
            max_tokens=1200,
        )
        return parse_plan(str(resp.get("content") or ""), goal)
    except Exception:  # noqa: BLE001
        logger.warning("协作规划调用 LLM 失败，使用兜底拆分 goal=%s", goal[:120], exc_info=True)
        return _fallback_plan(goal)


def _describe_verdict(verdict: str | None) -> str:
    return {"approve": "通过", "needs_review": "需要人工复核", "reject": "不通过"}.get(verdict or "", verdict or "")


def _extract_verdict(review_summary: str, task_statuses: list[str], review_ok: bool) -> str:
    text = review_summary or ""
    if not review_ok:
        return "needs_review"
    if any(word in text for word in ("不通过", "驳回", "未通过")):
        return "reject"
    if any(word in text for word in ("需要人工复核", "需人工复核", "需复核", "人工复核", "保留意见")):
        return "needs_review"
    if task_statuses and all(s == "failed" for s in task_statuses):
        return "reject"
    if any(s in ("failed", "cancelled") for s in task_statuses):
        return "needs_review"
    return "approve"


async def _team_status(team_id: str) -> str | None:
    from app.db_models import HarnessTeam

    async with AsyncSessionLocal() as db:
        row = await db.get(HarnessTeam, team_id)
        return row.status if row is not None else None


async def _create_task_session(team_id: str, task_id: int, *, project_id, profile_id, user_id, title: str, goal: str) -> str:
    from app.db_models import AgentSession

    from app.services.agent_harness import append_event

    session_id = uuid.uuid4().hex
    async with AsyncSessionLocal() as db:
        row = AgentSession(
            id=session_id,
            project_id=project_id,
            profile_id=profile_id,
            created_by=user_id,
            team_id=team_id,
            title=_clip(title or goal[:80], 200),
            goal=goal,
            status="queued",
        )
        db.add(row)
        await db.commit()
        await append_event(db, session_id, "session_created", {"goal": goal[:2000], "team_id": team_id}, summary="会话创建")
    return session_id


async def _session_outcome(session_id: str) -> tuple[str, str, int, int]:
    """读取子会话终态与结论摘要。"""
    from sqlalchemy import select

    from app.db_models import AgentSession, AgentEvent

    async with AsyncSessionLocal() as db:
        session = await db.get(AgentSession, session_id)
        status = session.status if session is not None else "failed"
        turns = int(session.turns_used or 0) if session is not None else 0
        calls = int(session.tool_calls_used or 0) if session is not None else 0
        events = (
            await db.execute(
                select(AgentEvent).where(AgentEvent.session_id == session_id).order_by(AgentEvent.seq.desc()).limit(30)
            )
        ).scalars().all()
        summary = ""
        for ev in events:
            payload = ev.payload or {}
            if ev.type == "session_finished" and payload.get("summary"):
                summary = str(payload.get("summary"))
                break
            if ev.type == "tool_result" and payload.get("name") == "finish" and payload.get("ok"):
                summary = str(payload.get("summary") or "")
                if summary:
                    break
        if not summary and session is not None:
            summary = str(session.last_error or "")
        return status, summary.strip(), turns, calls


async def _run_task(
    team_id: str,
    task_id: int,
    *,
    project_id,
    profile_id,
    user_id,
    executor: Callable[[str], Awaitable[Any]],
) -> dict:
    from app.db_models import HarnessTeamTask

    from app.services import harness_teams as team_svc

    async with AsyncSessionLocal() as db:
        task = await db.get(HarnessTeamTask, task_id)
        if task is None:
            return {"task_id": task_id, "status": "failed", "summary": "子任务不存在"}
        if task.status in ("cancelled", "failed", "completed"):
            return {"task_id": task_id, "status": task.status, "summary": task.result_summary or ""}
        task.status = "running"
        task.started_at = tz_now()
        await db.commit()
        title = task.title
        goal = task.goal

    if await _team_status(team_id) == "cancelled":
        async with AsyncSessionLocal() as db:
            task = await db.get(HarnessTeamTask, task_id)
            if task is not None and task.status not in ("completed", "failed", "cancelled"):
                task.status = "cancelled"
                task.finished_at = tz_now()
                await db.commit()
        return {"task_id": task_id, "status": "cancelled", "summary": ""}

    session_id = await _create_task_session(
        team_id, task_id, project_id=project_id, profile_id=profile_id, user_id=user_id, title=title, goal=goal
    )
    async with AsyncSessionLocal() as db:
        task = await db.get(HarnessTeamTask, task_id)
        if task is not None:
            task.session_id = session_id
        await db.commit()
    async with AsyncSessionLocal() as db:
        try:
            await team_svc.append_team_event(
                db, team_id, "task_started", {"task_id": task_id, "session_id": session_id, "title": title},
                summary=f"子任务「{title}」开始",
            )
        except Exception:  # noqa: BLE001
            logger.warning("写入 task_started 事件失败 team=%s", team_id, exc_info=True)

    error: str | None = None
    try:
        await executor(session_id)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        error = str(exc)[:2000]
        logger.exception("子任务执行异常 team=%s task=%s", team_id, task_id)
    status, summary, turns, calls = await _session_outcome(session_id)
    task_status = "completed" if status == "completed" else ("cancelled" if status == "cancelled" else "failed")
    if error:
        task_status = "failed"
        summary = summary or error

    async with AsyncSessionLocal() as db:
        task = await db.get(HarnessTeamTask, task_id)
        if task is not None:
            # 用户取消时任务可能已被置为 cancelled，保持取消态
            if task.status != "cancelled":
                task.status = task_status
            task.result_summary = _clip(summary, 8000) or None
            task.error = error or (None if task_status == "completed" else (summary or "会话未完成"))
            task.finished_at = tz_now()
            await db.commit()
    async with AsyncSessionLocal() as db:
        try:
            await team_svc.append_team_event(
                db, team_id, "task_finished",
                {"task_id": task_id, "session_id": session_id, "status": task_status, "turns": turns, "tool_calls": calls},
                summary=f"子任务「{title}」{ {'completed': '完成', 'failed': '失败', 'cancelled': '已取消'}.get(task_status, task_status)}：{_clip(summary, 220)}",
            )
        except Exception:  # noqa: BLE001
            logger.warning("写入 task_finished 事件失败 team=%s", team_id, exc_info=True)
    return {"task_id": task_id, "title": title, "status": task_status, "summary": summary, "session_id": session_id}


async def _run_review(
    team_row,
    task_results: list[dict],
    *,
    reviewer_profile_id,
    executor: Callable[[str], Awaitable[Any]],
) -> tuple[str, str, bool]:
    """执行审阅会话；返回 (verdict, summary, ok)。"""
    from app.db_models import AgentSession

    lines = []
    for item in task_results:
        lines.append(
            f"- 子任务「{item.get('title') or ''}」（{item.get('status')}）：{_clip(str(item.get('summary') or ''), 1200)}"
        )
    reviewer_goal = (
        f"{REVIEW_HINT}\n\n团队目标：{team_row.goal or ''}\n\n各子任务结果：\n" + ("\n".join(lines) or "- 无子任务结果")
    )
    session_id = await _create_task_session(
        team_row.id,
        0,
        project_id=team_row.project_id,
        profile_id=reviewer_profile_id,
        user_id=team_row.created_by,
        title="协作审阅",
        goal=reviewer_goal,
    )
    status, summary = "failed", ""
    try:
        await executor(session_id)
        status, summary, _turns, _calls = await _session_outcome(session_id)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        logger.exception("审阅会话执行失败 team=%s", team_row.id)
    verdict = _extract_verdict(summary, [str(r.get("status") or "") for r in task_results], status == "completed")
    # 097：模型常把结论放在正文而 finish.summary 为空；兜底正文并确保摘要里有明确结论
    label = {"approve": "通过", "needs_review": "需要人工复核", "reject": "不通过"}.get(verdict, verdict)
    text = (summary or "").strip()
    if not text:
        text = "审阅者未给出文字结论，请人工复核。"
    if not any(word in text for word in ("通过", "不通过", "需要人工复核", "需人工复核", "驳回")):
        text = f"评审结论：{label}。\n{text}"
    return verdict, text[:4000], status == "completed"


async def run_team(
    team_id: str,
    *,
    planner: Callable[[str, str], Awaitable[list[dict]]] | None = None,
    executor: Callable[[str], Awaitable[Any]] | None = None,
) -> str:
    """执行协作任务全流程；返回最终状态。"""
    from app.db_models import AgentProfile, HarnessTeam, HarnessTeamTask, Project

    from app.services import harness_knowledge as knowledge_svc
    from app.services import harness_report as report_svc
    from app.services import harness_teams as team_svc
    from core.agent_harness.runner import execute_session

    executor = executor or execute_session
    planner = planner or _plan_with_llm
    team_row = None
    try:
        async with AsyncSessionLocal() as db:
            team_row = await db.get(HarnessTeam, team_id)
            if team_row is None:
                logger.warning("协作任务不存在: %s", team_id)
                return "failed"
            if team_row.status in ("cancelled", "completed", "failed"):
                return team_row.status
            team_row.status = "planning"
            team_row.started_at = team_row.started_at or tz_now()
            await db.commit()
            project = await db.get(Project, team_row.project_id) if team_row.project_id else None
            project_name = getattr(project, "name", "") or ""
            goal = team_row.goal or ""
            worker_profile_id = team_row.worker_profile_id
            reviewer_profile_id = team_row.reviewer_profile_id or team_row.worker_profile_id
            user_id = team_row.created_by
            project_id = team_row.project_id
            max_parallel = int(team_row.max_parallel or 2)
            title = team_row.title or ""
        async with AsyncSessionLocal() as db:
            await team_svc.append_team_event(
                db, team_id, "team_planning", {"goal": goal[:2000]}, summary="开始规划子任务"
            )

        planned = await planner(goal, project_name)
        if not planned:
            planned = _fallback_plan(goal)

        if await _team_status(team_id) == "cancelled":
            return "cancelled"

        # 写入子任务
        async with AsyncSessionLocal() as db:
            existing = (
                await db.execute(
                    select(HarnessTeamTask).where(HarnessTeamTask.team_id == team_id)
                )
            ).scalars().all()
            start_seq = max((t.seq for t in existing), default=0) + 1
            for idx, item in enumerate(planned[:4]):
                db.add(
                    HarnessTeamTask(
                        team_id=team_id,
                        seq=start_seq + idx,
                        title=_clip(str(item.get("title") or ""), 200),
                        goal=_clip(str(item.get("goal") or ""), 4000),
                        profile_id=worker_profile_id,
                        status="queued",
                    )
                )
            team_row = await db.get(HarnessTeam, team_id)
            if team_row is not None:
                team_row.status = "running"
                team_row.started_at = team_row.started_at or tz_now()
            await db.commit()
            tasks = (
                await db.execute(
                    select(HarnessTeamTask).where(HarnessTeamTask.team_id == team_id).order_by(HarnessTeamTask.seq.asc())
                )
            ).scalars().all()
            task_ids = [(t.id, t.title, t.goal) for t in tasks if t.status == "queued"]
        async with AsyncSessionLocal() as db:
            await team_svc.append_team_event(
                db, team_id, "team_planned",
                {"tasks": [{"id": tid, "title": t, "goal": g[:500]} for tid, t, g in task_ids]},
                summary=f"规划出 {len(task_ids)} 个子任务",
            )

        if not task_ids:
            # 没有新任务（重复启动）：不覆盖已有状态
            async with AsyncSessionLocal() as db:
                row = await db.get(HarnessTeam, team_id)
                return row.status if row is not None else "failed"

        semaphore = asyncio.Semaphore(max(1, min(max_parallel, 4)))

        async def _limited(task_id: int) -> dict:
            async with semaphore:
                return await _run_task(
                    team_id,
                    task_id,
                    project_id=project_id,
                    profile_id=worker_profile_id,
                    user_id=user_id,
                    executor=executor,
                )

        results = await asyncio.gather(*[_limited(tid) for tid, _t, _g in task_ids], return_exceptions=True)
        task_results: list[dict] = []
        for item in results:
            if isinstance(item, BaseException):
                logger.error("协作子任务异常 team=%s", team_id, exc_info=(type(item), item, item.__traceback__))
                task_results.append({"status": "failed", "summary": str(item)[:500]})
            else:
                task_results.append(item)

        current = await _team_status(team_id)
        if current == "cancelled":
            return "cancelled"

        # 审阅
        try:
            async with AsyncSessionLocal() as db:
                row = await db.get(HarnessTeam, team_id)
                if row is None:
                    return "failed"
                row.status = "reviewing"
                await db.commit()
                review_row = row
            async with AsyncSessionLocal() as db:
                await team_svc.append_team_event(
                    db, team_id, "team_reviewing", {"tasks": len(task_results)}, summary="进入审阅阶段"
                )
            verdict, review_summary, review_ok = await _run_review(
                review_row, task_results, reviewer_profile_id=reviewer_profile_id, executor=executor
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("审阅阶段异常 team=%s", team_id)
            verdict = _extract_verdict("", [str(r.get("status") or "") for r in task_results], False)
            review_summary = f"审阅阶段异常：{exc}"
            review_ok = False

        if await _team_status(team_id) == "cancelled":
            return "cancelled"

        if not review_summary:
            parts = [f"「{r.get('title') or ''}」{r.get('status')}：{_clip(str(r.get('summary') or ''), 300)}" for r in task_results]
            review_summary = "\n".join(parts)[:4000]
        final_status = "completed" if verdict in ("approve", "needs_review") else "failed"
        if any(str(r.get("status") or "") == "failed" for r in task_results) and verdict == "approve":
            final_status = "completed"
        async with AsyncSessionLocal() as db:
            await team_svc.append_team_event(
                db, team_id, "team_review",
                {"verdict": verdict, "summary": review_summary[:2000], "tasks": [{"title": r.get("title"), "status": r.get("status")} for r in task_results]},
                summary=f"评审结论：{_describe_verdict(verdict)}",
            )
            await team_svc.append_team_event(
                db, team_id, "team_finished",
                {"verdict": verdict, "status": final_status},
                summary=f"协作任务结束：{_describe_verdict(verdict)}",
            )

        # 生成报告
        report_path = None
        try:
            async with AsyncSessionLocal() as db:
                report_path = await report_svc.write_team_report_html(db, team_id)
        except Exception:  # noqa: BLE001
            logger.warning("生成团队报告失败 team=%s", team_id, exc_info=True)

        # 沉淀知识
        knowledge = None
        try:
            async with AsyncSessionLocal() as db:
                fresh = await db.get(HarnessTeam, team_id)
                if fresh is not None:
                    knowledge = await knowledge_svc.capture_team_summary(
                        db,
                        team_row=fresh,
                        summary=review_summary,
                        tasks=[{"title": r.get("title"), "status": r.get("status"), "result_summary": r.get("summary")} for r in task_results],
                        verdict=_describe_verdict(verdict),
                    )
            if knowledge:
                async with AsyncSessionLocal() as db:
                    await team_svc.append_team_event(
                        db, team_id, "knowledge_captured",
                        {"knowledge_id": knowledge.get("id"), "title": knowledge.get("title")},
                        summary=f"沉淀团队经验：{knowledge.get('title')}",
                    )
        except Exception:  # noqa: BLE001
            logger.warning("沉淀团队知识失败 team=%s", team_id, exc_info=True)

        async with AsyncSessionLocal() as db:
            row = await db.get(HarnessTeam, team_id)
            if row is None or row.status == "cancelled":
                return "cancelled"
            row.status = final_status
            row.summary = _clip(review_summary, 8000) or None
            row.reviewer_verdict = verdict
            row.report_path = report_path
            row.finished_at = tz_now()
            if final_status == "failed" and not row.error:
                row.error = "审阅未通过" if verdict == "reject" else None
            await db.commit()
        return final_status
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("协作任务执行异常 team=%s", team_id)
        try:
            async with AsyncSessionLocal() as db:
                row = await db.get(HarnessTeam, team_id)
                if row is not None and row.status != "cancelled":
                    row.status = "failed"
                    row.error = str(exc)[:4000]
                    row.finished_at = tz_now()
                    await db.commit()
                await team_svc.append_team_event(
                    db, team_id, "team_finished", {"status": "failed", "error": str(exc)[:1000]}, summary=f"协作任务失败：{exc}"[:500]
                )
        except Exception:  # noqa: BLE001
            logger.exception("写入协作失败状态失败 team=%s", team_id)
        return "failed"


def spawn_team(team_id: str) -> asyncio.Task:
    task = asyncio.create_task(run_team(team_id))

    def _done(t: asyncio.Task) -> None:
        _TEAM_TASKS.discard(t)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.error("团队后台任务失败 team=%s", team_id, exc_info=(type(exc), exc, exc.__traceback__))

    _TEAM_TASKS.add(task)
    task.add_done_callback(_done)
    return task


async def recover_team_sessions() -> int:
    """启动时把中断的团队/子会话收敛，并补齐未生成报告的团队。"""
    from sqlalchemy import select

    from app.db_models import AgentSession, HarnessTeam, HarnessTeamTask

    from app.services import harness_teams as team_svc
    from app.services.agent_harness import transition_status

    recovered = 0
    async with AsyncSessionLocal() as db:
        teams = (
            await db.execute(select(HarnessTeam).where(HarnessTeam.status.in_(tuple(team_svc.ACTIVE_STATUSES))))
        ).scalars().all()
        for team in teams:
            team.status = "failed"
            team.error = team.error or "worker 重启，协作任务中断"
            team.finished_at = tz_now()
            recovered += 1
        tasks = (
            await db.execute(select(HarnessTeamTask).where(HarnessTeamTask.status.in_(("queued", "running"))))
        ).scalars().all()
        for task in tasks:
            if task.status == "running":
                task.status = "failed"
                task.error = task.error or "worker 重启，子任务中断"
                task.finished_at = tz_now()
            else:
                task.status = "failed"
                task.error = task.error or "worker 重启，子任务未开始"
                task.finished_at = tz_now()
        await db.commit()
        session_rows = (
            await db.execute(select(AgentSession).where(AgentSession.team_id.isnot(None)))
        ).scalars().all()
        for session in session_rows:
            if session.status in ("queued", "running", "paused", "waiting_approval", "stopping"):
                await transition_status(db, session.id, ("queued", "running", "paused", "waiting_approval", "stopping"), "interrupted")
    return recovered
