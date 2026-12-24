"""097 Harness 报告：HTML（只读分享/内嵌）与 PDF 生成。"""

from __future__ import annotations

import base64
import html
import io
import logging
import os
import secrets
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select

from app.tz import now as tz_now

logger = logging.getLogger(__name__)

STATUS_LABEL = {
    "queued": "排队中",
    "planning": "规划中",
    "running": "执行中",
    "reviewing": "评审中",
    "completed": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
    "waiting_approval": "等待审批",
    "paused": "已暂停",
    "interrupted": "已中断",
}
VERDICT_LABEL = {"approve": "评审通过", "needs_review": "需要人工复核", "reject": "评审不通过"}
BATCH_STATUS_LABEL = {
    "pending": "排队中",
    "running": "执行中",
    "passed": "全部通过",
    "partial": "部分通过",
    "failed": "失败",
    "cancelled": "已取消",
}
FAILURE_KIND_LABEL = {
    "env": "环境",
    "auth": "鉴权",
    "data": "数据",
    "assertion": "断言",
    "locator": "定位器",
    "script": "脚本",
    "unknown": "未知",
}
TYPE_LABEL = {
    "session_started": "开始执行",
    "session_finished": "执行结束",
    "session_stopped": "会话停止",
    "session_resumed": "会话恢复",
    "tool_call": "工具调用",
    "tool_result": "工具结果",
    "approval_requested": "等待审批",
    "approval_decided": "审批完成",
    "team_created": "团队创建",
    "team_planned": "规划完成",
    "team_review": "评审完成",
    "team_finished": "团队结束",
    "team_cancelled": "团队取消",
}
_ALLOWED_IMAGE_ROOTS = ("data/agent_harness", "reports")


def _iso(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _fmt_time(value) -> str:
    text = _iso(value)
    if not text:
        return "-"
    try:
        dt = datetime.fromisoformat(text)
        return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except Exception:  # noqa: BLE001
        return text[:19].replace("T", " ")


def _read_image(path: str | None) -> str | None:
    if not path:
        return None
    try:
        absolute = os.path.abspath(path)
        root = os.path.abspath(".")
        if not absolute.startswith(root + os.sep):
            return None
        rel = os.path.relpath(absolute, root).replace("\\", "/")
        if not any(rel.startswith(prefix) for prefix in _ALLOWED_IMAGE_ROOTS):
            return None
        if not os.path.isfile(absolute) or os.path.getsize(absolute) > 8 * 1024 * 1024:
            return None
        with open(absolute, "rb") as fh:
            data = base64.b64encode(fh.read()).decode("ascii")
        return f"data:image/png;base64,{data}"
    except Exception:  # noqa: BLE001
        logger.debug("报告读取截图失败 path=%s", path, exc_info=True)
        return None


def _event_summary(event) -> dict:
    etype = getattr(event, "type", "") or ""
    payload = getattr(event, "payload", None) or {}
    summary = getattr(event, "summary", None) or payload.get("summary") or ""
    if not summary:
        if etype == "session_started":
            summary = "开始执行目标"
        elif etype == "session_finished":
            summary = f"执行结束（{payload.get('status') or ''}）"
        elif etype == "tool_call":
            summary = f"调用 {payload.get('name') or '工具'}"
        elif etype == "tool_result":
            summary = payload.get("summary") or f"{payload.get('name') or '工具'} 完成"
        elif etype == "team_planned":
            summary = f"拆分为 {len(payload.get('tasks') or [])} 个子任务"
        elif etype == "team_review":
            summary = f"评审结论：{VERDICT_LABEL.get(str(payload.get('verdict') or ''), payload.get('verdict') or '')}"
        else:
            summary = TYPE_LABEL.get(etype, etype)
    return {
        "seq": getattr(event, "seq", 0) or 0,
        "type": etype,
        "label": TYPE_LABEL.get(etype, etype),
        "summary": str(summary)[:1200],
        "created_at": _fmt_time(getattr(event, "created_at", None)),
    }


def _extract_final_summary(events: list, fallback: str = "") -> str:
    for event in reversed(events):
        etype = getattr(event, "type", "") or ""
        payload = getattr(event, "payload", None) or {}
        if etype == "session_finished" and payload.get("summary"):
            return str(payload.get("summary"))
        if etype == "tool_result" and payload.get("name") == "finish" and payload.get("ok"):
            text = payload.get("summary") or ""
            if text:
                return str(text)
    return fallback or ""


async def _session_events(db, session_id: str, limit: int = 500) -> list:
    from app.db_models import AgentEvent as HarnessEvent

    return list(
        (
            await db.execute(
                select(HarnessEvent)
                .where(HarnessEvent.session_id == session_id)
                .order_by(HarnessEvent.seq.asc())
                .limit(limit)
            )
        ).scalars().all()
    )


async def _artifacts(db, session_id: str) -> list:
    from app.db_models import AgentArtifact as HarnessArtifact

    return list(
        (
            await db.execute(
                select(HarnessArtifact).where(HarnessArtifact.session_id == session_id).order_by(HarnessArtifact.id.asc())
            )
        ).scalars().all()
    )


def _image_entry(artifact, scenario: str = "") -> dict | None:
    kind = getattr(artifact, "kind", "") or ""
    if kind not in ("screenshot", "image"):
        return None
    data_uri = _read_image(getattr(artifact, "path", None))
    if not data_uri:
        return None
    return {
        "name": getattr(artifact, "name", "") or "截图",
        "scenario": scenario,
        "data_uri": data_uri,
        "created_at": _fmt_time(getattr(artifact, "created_at", None)),
    }


async def build_session_context(db, session_id: str, user=None) -> dict:
    from app.db_models import AgentProfile, HarnessMessage, HarnessTeam, Project, TestCase
    from app.services import agent_harness as harness_svc

    row = await harness_svc.get_session_row(db, session_id, user)
    profile = await db.get(AgentProfile, row.profile_id) if row.profile_id else None
    project = await db.get(Project, row.project_id) if row.project_id else None
    team = await db.get(HarnessTeam, row.team_id) if row.team_id else None
    case = await db.get(TestCase, row.solidified_case_id) if row.solidified_case_id else None
    events = await _session_events(db, session_id)
    images: list[dict] = []
    for artifact in await _artifacts(db, session_id):
        entry = _image_entry(artifact)
        if entry:
            images.append(entry)
        if len(images) >= 20:
            break
    messages = list(
        (
            await db.execute(
                select(HarnessMessage).where(HarnessMessage.session_id == session_id).order_by(HarnessMessage.id.asc()).limit(60)
            )
        ).scalars().all()
    )
    summary = _extract_final_summary(events, fallback="")
    return {
        "kind": "session",
        "id": row.id,
        "title": row.title or "Harness 会话",
        "goal": row.goal or "",
        "status": row.status,
        "status_label": STATUS_LABEL.get(row.status, row.status),
        "project_name": getattr(project, "name", None) or "",
        "profile_name": getattr(profile, "display_name", None) or getattr(profile, "name", None) or "",
        "model": row.model or "",
        "turns_used": row.turns_used or 0,
        "tool_calls_used": row.tool_calls_used or 0,
        "summary": summary,
        "error": row.last_error or "",
        "created_at": _fmt_time(row.created_at),
        "started_at": _fmt_time(row.started_at),
        "finished_at": _fmt_time(row.finished_at),
        "team_id": row.team_id,
        "team_title": getattr(team, "title", None) or "",
        "solidified_case_id": row.solidified_case_id,
        "solidified_case_name": getattr(case, "name", None) or "",
        "share_token": getattr(row, "share_token", None) or "",
        "events": [_event_summary(e) for e in events],
        "messages": [
            {
                "role": m.role,
                "content": (m.content or "")[:5000],
                "created_at": _fmt_time(m.created_at),
            }
            for m in messages
        ],
        "images": images,
        "team_tasks": [],
        "reviewer_verdict": None,
        "knowledge": [],
    }


async def build_team_context(db, team_id: str, user=None) -> dict:
    from app.db_models import AgentProfile, HarnessTeam, HarnessTeamTask, Project
    from app.services import harness_teams as team_svc

    team = await team_svc.get_team_row(db, team_id, user)
    project = await db.get(Project, team.project_id) if team.project_id else None
    worker = await db.get(AgentProfile, team.worker_profile_id) if team.worker_profile_id else None
    reviewer = await db.get(AgentProfile, team.reviewer_profile_id) if team.reviewer_profile_id else None
    tasks = list(
        (
            await db.execute(select(HarnessTeamTask).where(HarnessTeamTask.team_id == team_id).order_by(HarnessTeamTask.seq.asc()))
        ).scalars().all()
    )
    images: list[dict] = []
    task_items: list[dict] = []
    all_events: list = []
    for task in tasks:
        task_item = team_svc.task_dict(task)
        if task.session_id:
            try:
                from app.db_models import AgentSession

                session_row = await db.get(AgentSession, task.session_id)
                if session_row is not None:
                    events = await _session_events(db, task.session_id)
                    task_item["summary"] = _extract_final_summary(events, fallback="")[:4000]
                    task_item["turns_used"] = session_row.turns_used or 0
                    task_item["tool_calls_used"] = session_row.tool_calls_used or 0
                    for artifact in await _artifacts(db, task.session_id):
                        entry = _image_entry(artifact, scenario=f"任务 {task.seq} · {task.title}")
                        if entry:
                            images.append(entry)
                        if len(images) >= 24:
                            break
            except Exception:  # noqa: BLE001
                logger.warning("团队报告读取子会话失败 task=%s", task.id, exc_info=True)
        task_items.append(task_item)

    events = await team_svc.list_team_events(db, team_id, limit=500)
    for event in events:
        all_events.append(
            {
                "seq": event.get("seq", 0),
                "type": event.get("type", ""),
                "label": TYPE_LABEL.get(event.get("type", ""), event.get("type", "")),
                "summary": event.get("summary") or TYPE_LABEL.get(event.get("type", ""), ""),
                "created_at": _fmt_time(event.get("created_at")),
            }
        )
    knowledge = []
    try:
        from app.db_models import HarnessKnowledge

        rows = (
            await db.execute(
                select(HarnessKnowledge)
                .where(HarnessKnowledge.source_team_id == team_id, HarnessKnowledge.enabled.is_(True))
                .order_by(HarnessKnowledge.id.asc())
                .limit(20)
            )
        ).scalars().all()
        knowledge = [{"title": r.title, "content": r.content, "tags": r.tags or ""} for r in rows]
    except Exception:  # noqa: BLE001
        pass

    return {
        "kind": "team",
        "id": team.id,
        "title": team.title or "Harness 协作任务",
        "goal": team.goal or "",
        "status": team.status,
        "status_label": STATUS_LABEL.get(team.status, team.status),
        "project_name": getattr(project, "name", None) or "",
        "profile_name": getattr(worker, "display_name", None) or getattr(worker, "name", None) or "",
        "reviewer_name": getattr(reviewer, "display_name", None) or getattr(reviewer, "name", None) or "",
        "model": "",
        "turns_used": sum(int(t.get("turns_used") or 0) for t in task_items),
        "tool_calls_used": sum(int(t.get("tool_calls_used") or 0) for t in task_items),
        "summary": team.summary or "",
        "error": team.error or "",
        "reviewer_verdict": team.reviewer_verdict,
        "reviewer_verdict_label": VERDICT_LABEL.get(team.reviewer_verdict or "", team.reviewer_verdict or ""),
        "created_at": _fmt_time(team.created_at),
        "started_at": _fmt_time(team.started_at),
        "finished_at": _fmt_time(team.finished_at),
        "share_token": getattr(team, "share_token", None) or "",
        "tasks": task_items,
        "events": all_events,
        "images": images,
        "messages": [],
        "knowledge": knowledge,
    }


async def build_batch_context(db, batch_id: int, user=None) -> dict:
    """098：批次执行上下文（批次报告 HTML/PDF/分享共用）。"""
    from app.db_models import HarnessInsight, Project, RunBatch, TestCase, TestRun
    from app.services.access import can_access_project

    try:
        bid = int(batch_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=404, detail="批次不存在") from None
    batch = await db.get(RunBatch, bid)
    if batch is None or (user is not None and not can_access_project(user, batch.project_id)):
        raise HTTPException(status_code=404, detail="批次不存在")
    project = await db.get(Project, batch.project_id) if batch.project_id else None
    rows = list(
        (
            await db.execute(
                select(TestRun, TestCase)
                .outerjoin(TestCase, TestCase.id == TestRun.case_id)
                .where(TestRun.batch_id == batch.id)
                .order_by(TestRun.id.asc())
            )
        ).all()
    )
    runs: list[dict] = []
    for run, case in rows:
        status = str(run.status or "")
        runs.append(
            {
                "run_id": int(run.id),
                "case_id": run.case_id,
                "case_name": (case.name if case is not None else None) or getattr(run, "display_name", None) or "自定义请求",
                "case_kind": (case.case_kind if case is not None else None) or "api",
                "status": status,
                "status_label": {"passed": "通过", "failed": "失败", "error": "异常", "running": "执行中", "pending": "等待"}.get(status, status or "-"),
                "failure_kind": getattr(run, "failure_kind", None),
                "failure_kind_label": FAILURE_KIND_LABEL.get(str(getattr(run, "failure_kind", None) or ""), ""),
                "failure_reason": getattr(run, "failure_reason", None) or "",
                "duration": getattr(run, "duration", None),
                "started_at": _fmt_time(getattr(run, "started_at", None)),
                "finished_at": _fmt_time(getattr(run, "finished_at", None)),
                "worker_label": getattr(run, "worker_label", None),
                "shard_index": getattr(run, "shard_index", None),
            }
        )
    failure_summary = batch.failure_summary if isinstance(batch.failure_summary, dict) else {}
    failed_runs = [r for r in runs if r["status"] in ("failed", "error")]
    analysis = None
    try:
        insight = (
            await db.execute(
                select(HarnessInsight).where(
                    HarnessInsight.kind == "batch_analysis",
                    HarnessInsight.entity_id == str(batch.id),
                )
            )
        ).scalars().first()
        if insight is not None and isinstance(insight.content, dict):
            analysis = {
                "verdict": insight.content.get("verdict") or "",
                "failures": list(insight.content.get("failures") or []),
                "actions": list(insight.content.get("actions") or []),
                "confidence": insight.content.get("confidence"),
                "source": insight.source,
                "model": insight.model,
                "generated_at": _fmt_time(insight.generated_at),
            }
    except Exception:  # noqa: BLE001
        logger.warning("批次报告读取分析缓存失败 batch=%s", batch.id, exc_info=True)
    if analysis is not None and analysis.get("verdict"):
        summary = str(analysis["verdict"])
    elif failure_summary:
        bits = "、".join(f"{FAILURE_KIND_LABEL.get(str(k), str(k))} {v}" for k, v in failure_summary.items())
        summary = f"共 {batch.total_cases or len(runs)} 条用例，通过 {batch.passed or 0}、失败 {batch.failed or 0}；失败分类：{bits}。"
    else:
        summary = f"共 {batch.total_cases or len(runs)} 条用例，通过 {batch.passed or 0}、失败 {batch.failed or 0}。"
    return {
        "kind": "batch",
        "id": int(batch.id),
        "batch_id": int(batch.id),
        "title": batch.name or f"批次 #{batch.id}",
        "goal": f"批次 #{batch.id} · {getattr(project, 'name', None) or ''}".strip(" ·"),
        "status": batch.status or "",
        "status_label": BATCH_STATUS_LABEL.get(str(batch.status or ""), str(batch.status or "")),
        "project_id": batch.project_id,
        "project_name": getattr(project, "name", None) or "",
        "profile_name": f"并发 {getattr(batch, 'parallelism', None) or 1}",
        "reviewer_name": "",
        "model": (analysis or {}).get("model") or "",
        "turns_used": 0,
        "tool_calls_used": 0,
        "summary": summary,
        "error": "",
        "reviewer_verdict": "",
        "reviewer_verdict_label": "",
        "created_at": _fmt_time(getattr(batch, "created_at", None)),
        "started_at": _fmt_time(getattr(batch, "started_at", None)),
        "finished_at": _fmt_time(getattr(batch, "finished_at", None)),
        "share_token": getattr(batch, "share_token", None) or "",
        "parallelism": getattr(batch, "parallelism", None),
        "shard_count": getattr(batch, "shard_count", None),
        "total_cases": int(batch.total_cases or len(runs)),
        "passed": int(batch.passed or 0),
        "failed": int(batch.failed or 0),
        "failure_summary": failure_summary,
        "failure_kinds": "、".join(
            f"{FAILURE_KIND_LABEL.get(str(k), str(k))} {v}" for k, v in failure_summary.items()
        ),
        "failed_runs": failed_runs,
        "runs": runs,
        "analysis": analysis,
        "tasks": [],
        "events": [],
        "images": [],
        "messages": [],
        "knowledge": [],
    }


def _badge_class(status: str) -> str:
    if status in ("completed", "passed"):
        return "ok"
    if status in ("failed", "cancelled", "interrupted"):
        return "bad"
    if status in ("running", "reviewing", "planning"):
        return "run"
    return "wait"


def render_report_html(context: dict) -> str:
    esc = html.escape
    title = esc(context.get("title") or "Harness 报告")
    kind = context.get("kind")
    kind_label = {"team": "多 Agent 协作报告", "batch": "批次执行报告"}.get(kind, "Harness 会话报告")
    status = context.get("status") or ""
    parts: list[str] = []
    parts.append(
        f"""<div class="hero">
  <div class="kicker">{esc(kind_label)}</div>
  <h1>{title}</h1>
  <div class="badges">
    <span class="badge {_badge_class(status)}">{esc(context.get('status_label') or status)}</span>
    {f'<span class="badge info">{esc(context.get("reviewer_verdict_label") or "")}</span>' if context.get("reviewer_verdict") else ''}
    {f'<span class="badge">{esc(context.get("project_name") or "")}</span>' if context.get("project_name") else ''}
  </div>
  <div class="goal">{esc(context.get('goal') or '')}</div>
</div>"""
    )

    if kind == "batch":
        p = context.get("passed", 0)
        f = context.get("failed", 0)
        total = context.get("total_cases", 0)
        meta_rows = [
            ("项目", context.get("project_name") or "-"),
            ("用例", f"{total} 条 · 通过 {p} / 失败 {f}"),
            ("并发 / 分片", f"{context.get('parallelism') or 1} / {context.get('shard_count') or 1}"),
            ("开始时间", context.get("started_at") or "-"),
            ("结束时间", context.get("finished_at") or "-"),
        ]
    else:
        meta_rows = [
            ("项目", context.get("project_name") or "-"),
            ("执行画像", context.get("profile_name") or "-"),
            ("开始时间", context.get("started_at") or "-"),
            ("结束时间", context.get("finished_at") or "-"),
            ("轮次 / 工具调用", f"{context.get('turns_used', 0)} / {context.get('tool_calls_used', 0)}"),
        ]
    if context.get("model"):
        meta_rows.append(("模型", context.get("model")))
    if context.get("solidified_case_name"):
        meta_rows.append(("固化用例", context.get("solidified_case_name")))
    parts.append('<div class="meta">' + "".join(f'<div><span>{esc(k)}</span><b>{esc(str(v))}</b></div>' for k, v in meta_rows) + "</div>")

    summary = context.get("summary") or ""
    error = context.get("error") or ""
    if summary or error:
        block = ['<section><h2>摘要</h2><div class="summary">']
        if summary:
            block.append(f"<p>{esc(summary).replace(chr(10), '<br/>')}</p>")
        if error:
            block.append(f'<p class="error">{esc(error)}</p>')
        block.append("</div></section>")
        parts.append("".join(block))

    if kind == "team":
        tasks = context.get("tasks") or []
        rows = []
        for task in tasks:
            rows.append(
                "<tr>"
                f"<td>{task.get('seq')}</td>"
                f"<td><b>{esc(task.get('title') or '')}</b><div class=\"sub\">{esc((task.get('goal') or '')[:300])}</div></td>"
                f"<td><span class=\"badge {_badge_class(task.get('status') or '')}\">{esc(STATUS_LABEL.get(task.get('status') or '', task.get('status') or ''))}</span></td>"
                f"<td>{esc((task.get('result_summary') or '')[:600])}</td>"
                "</tr>"
            )
        parts.append(
            '<section><h2>子任务与结果</h2><div class="table-wrap"><table><thead><tr><th>#</th><th>目标</th><th>状态</th><th>结果摘要</th></tr></thead><tbody>'
            + "".join(rows)
            + "</tbody></table></div></section>"
        )

    if kind == "batch":
        runs = context.get("runs") or []
        if runs:
            run_rows = []
            for run in runs:
                reason = run.get("failure_reason") or ""
                run_rows.append(
                    "<tr>"
                    f"<td>{esc(str(run.get('run_id') or ''))}</td>"
                    f"<td><b>{esc(run.get('case_name') or '')}</b><div class=\"sub\">{esc(run.get('case_kind') or '')}</div></td>"
                    f"<td><span class=\"badge {_badge_class(run.get('status') or '')}\">{esc(run.get('status_label') or run.get('status') or '')}</span></td>"
                    f"<td>{esc(run.get('failure_kind_label') or run.get('failure_kind') or '-')}</td>"
                    f"<td>{esc((reason or '-')[:400])}</td>"
                    "</tr>"
                )
            parts.append(
                '<section><h2>执行明细</h2><div class="table-wrap"><table><thead><tr><th>Run</th><th>用例</th><th>状态</th><th>失败分类</th><th>失败原因</th></tr></thead><tbody>'
                + "".join(run_rows)
                + "</tbody></table></div></section>"
            )
        analysis = context.get("analysis") or {}
        failures = analysis.get("failures") or []
        if analysis.get("verdict") or failures:
            block = ['<section><h2>根因分析</h2><div class="summary">']
            if analysis.get("verdict"):
                block.append(f"<p>{esc(str(analysis.get('verdict')))}</p>")
            if analysis.get("source"):
                block.append(
                    f'<p class="sub">来源：{esc(str(analysis.get("source")))}'
                    + (f" · 置信度 {esc(str(analysis.get('confidence')))}" if analysis.get("confidence") is not None else "")
                    + "</p>"
                )
            block.append("</div>")
            if failures:
                frows = []
                for item in failures[:30]:
                    frows.append(
                        "<tr>"
                        f"<td>{esc(str(item.get('run_id') or ''))}</td>"
                        f"<td>{esc(str(item.get('case_name') or ''))}</td>"
                        f"<td>{esc(str(item.get('failure_kind') or '-'))}</td>"
                        f"<td>{esc(str(item.get('root_cause') or '')[:500])}</td>"
                        f"<td>{esc(str(item.get('suggestion') or '')[:300])}</td>"
                        "</tr>"
                    )
                block.append(
                    '<div class="table-wrap"><table><thead><tr><th>Run</th><th>用例</th><th>分类</th><th>根因</th><th>建议</th></tr></thead><tbody>'
                    + "".join(frows)
                    + "</tbody></table></div>"
                )
            block.append("</section>")
            parts.append("".join(block))

    images = context.get("images") or []
    if images:
        items = []
        for img in images:
            items.append(
                '<figure><img loading="lazy" src="'
                + img["data_uri"]
                + '" alt="'
                + esc(img.get("name") or "截图")
                + '"/><figcaption>'
                + esc(img.get("name") or "截图")
                + (f" · {esc(img.get('scenario'))}" if img.get("scenario") else "")
                + f" · {esc(img.get('created_at') or '')}</figcaption></figure>"
            )
        parts.append('<section><h2>截图证据</h2><div class="gallery">' + "".join(items) + "</div></section>")

    events = context.get("events") or []
    if events:
        rows = []
        for ev in events:
            rows.append(
                '<li><span class="t">'
                + esc(ev.get("created_at") or "")
                + '</span><span class="tag">'
                + esc(ev.get("label") or ev.get("type") or "")
                + "</span><span class=\"s\">"
                + esc(ev.get("summary") or "")
                + "</span></li>"
            )
        parts.append('<section><h2>执行时间线</h2><ol class="timeline">' + "".join(rows) + "</ol></section>")

    knowledge = context.get("knowledge") or []
    if knowledge:
        items = "".join(
            f'<div class="know"><b>{esc(k.get("title") or "")}</b><p>{esc(k.get("content") or "")}</p><span>{esc(k.get("tags") or "")}</span></div>'
            for k in knowledge
        )
        parts.append("<section><h2>沉淀的团队经验</h2>" + items + "</section>")

    parts.append(
        f'<div class="footer">VoyanTest · Harness Workspace · 生成于 {esc(tz_now().astimezone().strftime("%Y-%m-%d %H:%M:%S"))}</div>'
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{title} · VoyanTest Harness</title>
<style>
:root{{color-scheme:light;--ink:#0f172a;--muted:#64748b;--line:#e2e8f0;--brand:#0369a1;--bg:#f6f8fb}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Noto Sans SC",sans-serif;line-height:1.65}}
.page{{max-width:900px;margin:0 auto;padding:28px 18px 48px}}
.hero{{background:linear-gradient(135deg,#0b4f8a,#0369a1 55%,#0ea5e9);color:#fff;border-radius:20px;padding:28px 28px 24px;box-shadow:0 18px 48px rgba(3,105,161,.22)}}
.kicker{{font-size:12px;letter-spacing:.14em;text-transform:uppercase;opacity:.82;font-weight:700}}
.hero h1{{margin:8px 0 12px;font-size:28px;line-height:1.3}}
.goal{{margin-top:14px;font-size:14px;background:rgba(255,255,255,.13);padding:12px 14px;border-radius:12px;white-space:pre-wrap}}
.badges{{display:flex;flex-wrap:wrap;gap:8px}}
.badge{{display:inline-block;padding:4px 10px;border-radius:999px;font-size:12px;font-weight:700;background:#e2e8f0;color:#334155}}
.badge.ok{{background:#dcfce7;color:#166534}} .badge.bad{{background:#fee2e2;color:#991b1b}} .badge.run{{background:#e0f2fe;color:#075985}} .badge.wait{{background:#fef3c7;color:#92400e}} .badge.info{{background:rgba(255,255,255,.22);color:#fff}}
.meta{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:18px 0 0}}
.meta>div{{background:#fff;border:1px solid var(--line);border-radius:12px;padding:10px 12px;display:flex;flex-direction:column;gap:2px}}
.meta span{{font-size:11px;color:var(--muted)}} .meta b{{font-size:13px;font-weight:650;word-break:break-word}}
section{{background:#fff;border:1px solid var(--line);border-radius:16px;padding:20px 22px;margin-top:16px}}
h2{{margin:0 0 12px;font-size:17px}}
.summary p{{margin:0 0 10px;font-size:14px;white-space:pre-wrap;word-break:break-word}}
.error{{color:#b91c1c;background:#fef2f2;border-radius:8px;padding:10px 12px}}
.table-wrap{{overflow-x:auto}} table{{width:100%;border-collapse:collapse;font-size:13px;min-width:620px}}
th,td{{text-align:left;padding:9px 10px;border-bottom:1px solid var(--line);vertical-align:top}} th{{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.06em}}
.sub{{color:var(--muted);font-size:12px;margin-top:3px}}
.gallery{{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px}}
figure{{margin:0;background:#f8fafc;border:1px solid var(--line);border-radius:12px;overflow:hidden}}
figure img{{display:block;width:100%;height:auto}} figcaption{{padding:8px 10px;font-size:11px;color:var(--muted);word-break:break-word}}
.timeline{{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:8px}}
.timeline li{{display:flex;flex-wrap:wrap;gap:6px 10px;font-size:13px;border-left:3px solid #bae6fd;padding:4px 0 4px 10px}}
.timeline .t{{color:var(--muted);font-size:11px;min-width:132px}} .timeline .tag{{font-weight:700;color:#075985;min-width:66px}} .timeline .s{{flex:1;min-width:180px;word-break:break-word}}
.know{{border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin-bottom:8px}} .know p{{margin:4px 0;font-size:13px;white-space:pre-wrap}} .know span{{font-size:11px;color:var(--muted)}}
.footer{{text-align:center;color:var(--muted);font-size:11px;margin-top:22px}}
@media (max-width:640px){{.page{{padding:12px 10px 32px}}.hero{{padding:20px 18px;border-radius:16px}}.hero h1{{font-size:22px}}section{{padding:16px 14px;border-radius:14px}}}}
</style></head><body><div class="page">{"".join(parts)}</div></body></html>"""


_PRINT_CSS = """
@page { size: A4; margin: 16mm 14mm; }
body { font-family: sans-serif; color: #0f172a; }
"""


def generate_pdf(context: dict) -> bytes:
    """用 reportlab 生成中文 PDF（DroidSansFallback 字体），返回字节。"""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Image as RLImage
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    font_name = "Helvetica"
    for candidate in (
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ):
        if os.path.isfile(candidate):
            try:
                pdfmetrics.registerFont(TTFont("VoyanCJK", candidate))
                font_name = "VoyanCJK"
                break
            except Exception:  # noqa: BLE001
                logger.warning("注册 PDF 字体失败: %s", candidate, exc_info=True)

    def esc(text) -> str:
        return (
            str(text or "")
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace("\n", "<br/>")
        )

    title_style = ParagraphStyle("title", fontName=font_name, fontSize=19, leading=26, textColor=colors.HexColor("#0b4f8a"), spaceAfter=6)
    kicker_style = ParagraphStyle("kicker", fontName=font_name, fontSize=9, leading=12, textColor=colors.HexColor("#0369a1"), spaceAfter=2)
    h2_style = ParagraphStyle("h2", fontName=font_name, fontSize=13, leading=18, textColor=colors.HexColor("#0b4f8a"), spaceBefore=12, spaceAfter=6)
    body_style = ParagraphStyle("body", fontName=font_name, fontSize=9.6, leading=15, textColor=colors.HexColor("#1e293b"), spaceAfter=4)
    small_style = ParagraphStyle("small", fontName=font_name, fontSize=8.2, leading=12, textColor=colors.HexColor("#475569"), spaceAfter=2)
    cell_style = ParagraphStyle("cell", fontName=font_name, fontSize=8.2, leading=12, textColor=colors.HexColor("#1e293b"))

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=16 * mm,
        title=(context.get("title") or "Harness Report"),
        author="VoyanTest Harness",
    )
    story: list = []
    kind = context.get("kind")
    kind_label = {"team": "多 Agent 协作报告", "batch": "批次执行报告"}.get(kind, "Harness 会话报告")
    story.append(Paragraph(esc(kind_label), kicker_style))
    story.append(Paragraph(esc(context.get("title") or "Harness 报告"), title_style))
    if kind == "batch":
        meta_bits = [
            f"状态：{context.get('status_label') or context.get('status') or '-'}",
            f"项目：{context.get('project_name') or '-'}",
            f"用例：{context.get('total_cases', 0)} 条（通过 {context.get('passed', 0)} / 失败 {context.get('failed', 0)}）",
            f"并发/分片：{context.get('parallelism') or 1} / {context.get('shard_count') or 1}",
        ]
    else:
        meta_bits = [
            f"状态：{context.get('status_label') or context.get('status') or '-'}",
            f"项目：{context.get('project_name') or '-'}",
            f"执行画像：{context.get('profile_name') or '-'}",
        ]
        if context.get("reviewer_verdict"):
            meta_bits.append(f"评审：{context.get('reviewer_verdict_label') or context.get('reviewer_verdict')}")
    meta_bits.append(f"时间：{context.get('started_at') or '-'} ~ {context.get('finished_at') or '-'}")
    if kind != "batch":
        meta_bits.append(f"轮次/工具：{context.get('turns_used', 0)} / {context.get('tool_calls_used', 0)}")
    story.append(Paragraph("　·　".join(esc(b) for b in meta_bits), small_style))
    story.append(Spacer(1, 4))
    story.append(Paragraph("目标", h2_style))
    story.append(Paragraph(esc(context.get("goal") or "-"), body_style))

    summary = context.get("summary") or ""
    error = context.get("error") or ""
    if summary or error:
        story.append(Paragraph("摘要", h2_style))
        if summary:
            story.append(Paragraph(esc(summary), body_style))
        if error:
            story.append(Paragraph("错误：" + esc(error), ParagraphStyle("err", parent=body_style, textColor=colors.HexColor("#b91c1c"))))

    if kind == "team":
        tasks = context.get("tasks") or []
        if tasks:
            story.append(Paragraph("子任务与结果", h2_style))
            rows = [[Paragraph("序号", cell_style), Paragraph("目标", cell_style), Paragraph("状态", cell_style), Paragraph("结果摘要", cell_style)]]
            for task in tasks:
                rows.append(
                    [
                        Paragraph(str(task.get("seq") or ""), cell_style),
                        Paragraph(esc(task.get("title") or "") + "<br/>" + esc((task.get("goal") or "")[:160]), cell_style),
                        Paragraph(esc(STATUS_LABEL.get(task.get("status") or "", task.get("status") or "")), cell_style),
                        Paragraph(esc((task.get("result_summary") or "")[:700]), cell_style),
                    ]
                )
            table = Table(rows, colWidths=[12 * mm, 52 * mm, 20 * mm, 92 * mm], repeatRows=1)
            table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0f2fe")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                        ("LEFTPADDING", (0, 0), (-1, -1), 4),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            story.append(table)
            story.append(Spacer(1, 6))

    if kind == "batch":
        runs = context.get("runs") or []
        if runs:
            story.append(Paragraph("执行明细", h2_style))
            rows = [[Paragraph(h, cell_style) for h in ("Run", "用例", "状态", "失败分类", "失败原因")]]
            for run in runs[:80]:
                rows.append(
                    [
                        Paragraph(str(run.get("run_id") or ""), cell_style),
                        Paragraph(esc(run.get("case_name") or ""), cell_style),
                        Paragraph(esc(run.get("status_label") or run.get("status") or ""), cell_style),
                        Paragraph(esc(run.get("failure_kind_label") or run.get("failure_kind") or "-"), cell_style),
                        Paragraph(esc((run.get("failure_reason") or "-")[:500]), cell_style),
                    ]
                )
            table = Table(rows, colWidths=[12 * mm, 42 * mm, 18 * mm, 18 * mm, 86 * mm], repeatRows=1)
            table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0f2fe")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                        ("LEFTPADDING", (0, 0), (-1, -1), 4),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            story.append(table)
            story.append(Spacer(1, 6))
        analysis = context.get("analysis") or {}
        failures = analysis.get("failures") or []
        if analysis.get("verdict") or failures:
            story.append(Paragraph("根因分析", h2_style))
            if analysis.get("verdict"):
                story.append(Paragraph(esc(analysis.get("verdict")), body_style))
            if analysis.get("source"):
                source_line = f"来源：{analysis.get('source')}"
                if analysis.get("confidence") is not None:
                    source_line += f" · 置信度 {analysis.get('confidence')}"
                story.append(Paragraph(esc(source_line), small_style))
            if failures:
                rows = [[Paragraph(h, cell_style) for h in ("Run", "用例", "分类", "根因", "建议")]]
                for item in failures[:30]:
                    rows.append(
                        [
                            Paragraph(str(item.get("run_id") or ""), cell_style),
                            Paragraph(esc(item.get("case_name") or ""), cell_style),
                            Paragraph(esc(item.get("failure_kind") or "-"), cell_style),
                            Paragraph(esc((item.get("root_cause") or "")[:500]), cell_style),
                            Paragraph(esc((item.get("suggestion") or "")[:300]), cell_style),
                        ]
                    )
                table = Table(rows, colWidths=[12 * mm, 34 * mm, 14 * mm, 66 * mm, 50 * mm], repeatRows=1)
                table.setStyle(
                    TableStyle(
                        [
                            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0f2fe")),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                            ("LEFTPADDING", (0, 0), (-1, -1), 4),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                            ("TOPPADDING", (0, 0), (-1, -1), 4),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                        ]
                    )
                )
                story.append(table)
                story.append(Spacer(1, 6))

    images = context.get("images") or []
    if images:
        story.append(Paragraph("截图证据", h2_style))
        shown = 0
        for img in images:
            if shown >= 12:
                break
            try:
                raw = base64.b64decode((img.get("data_uri") or "").split(",", 1)[-1])
                rl_img = RLImage(io.BytesIO(raw))
                max_w = 172 * mm
                if rl_img.drawWidth > max_w:
                    ratio = max_w / rl_img.drawWidth
                    rl_img.drawWidth = max_w
                    rl_img.drawHeight = rl_img.drawHeight * ratio
                story.append(rl_img)
                caption = (img.get("name") or "截图") + (f" · {img.get('scenario')}" if img.get("scenario") else "")
                story.append(Paragraph(esc(caption), small_style))
                story.append(Spacer(1, 4))
                shown += 1
            except Exception:  # noqa: BLE001
                logger.debug("PDF 图片嵌入失败", exc_info=True)

    events = context.get("events") or []
    if events:
        story.append(Paragraph("执行时间线", h2_style))
        for ev in events[:80]:
            story.append(
                Paragraph(
                    f"<b>{esc(ev.get('created_at') or '')}</b>　{esc(ev.get('label') or '')}：{esc((ev.get('summary') or '')[:260])}",
                    small_style,
                )
            )

    knowledge = context.get("knowledge") or []
    if knowledge:
        story.append(Paragraph("沉淀的团队经验", h2_style))
        for item in knowledge[:10]:
            story.append(Paragraph(f"<b>{esc(item.get('title') or '')}</b>", body_style))
            story.append(Paragraph(esc((item.get("content") or "")[:1200]), small_style))

    story.append(Spacer(1, 10))
    story.append(Paragraph("VoyanTest · Harness Workspace", small_style))

    def _footer(canvas, doc_obj):
        canvas.saveState()
        canvas.setFont(font_name, 8)
        canvas.setFillColor(colors.HexColor("#64748b"))
        canvas.drawString(14 * mm, 8 * mm, "VoyanTest · Harness 报告")
        canvas.drawRightString(A4[0] - 14 * mm, 8 * mm, f"第 {doc_obj.page} 页")
        canvas.restoreState()

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


async def write_team_report_html(db, team_id: str) -> str | None:
    """生成团队报告的静态 HTML 并返回相对路径（/reports 可访问）。"""
    try:
        context = await build_team_context(db, team_id, user=None)
        dir_path = os.path.join("reports", "harness_teams", team_id)
        os.makedirs(dir_path, exist_ok=True)
        path = os.path.join(dir_path, "report.html")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(render_report_html(context))
        return path.replace("\\", "/")
    except Exception:  # noqa: BLE001
        logger.warning("生成团队报告 HTML 失败 team=%s", team_id, exc_info=True)
        return None


async def get_or_create_share_token(db, *, session=None, team=None, batch=None) -> str:
    target = session if session is not None else team if team is not None else batch
    if target is None:
        raise ValueError("missing share target")
    token = getattr(target, "share_token", None)
    if not token:
        token = secrets.token_hex(12)
        target.share_token = token
        target.share_created_at = tz_now()
        await db.commit()
    return token
