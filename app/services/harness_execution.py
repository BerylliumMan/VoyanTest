"""098 Harness 执行中心服务：计划预览、启动、停止、重跑、批次与资源状态。"""

from __future__ import annotations

import logging
import math
from typing import Any

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import func, or_, select

from app import models
from app.config import get_settings
from app.crud import run as crud_run
from app.crud import testcase as crud_case
from app.db_models import (
    Environment,
    Project,
    QueuedJob,
    RunBatch,
    TestCase,
    TestRun,
    WorkerHeartbeat,
)
from app.services.access import allowed_project_ids, ensure_project_access
from app.services.batch_lifecycle import spawn_batch_task  # noqa: F401  (保持与生命周期入口一致)
from app.services.batch_stop import stop_batch_core
from app.services.harness_changes import record_change
from app.tz import now as tz_now

logger = logging.getLogger(__name__)

BROWSERS = ("chromium", "firefox", "webkit")


# ── 权限/查找辅助 ──────────────────────────────────────────


async def _project_or_404(db, user, project_id: Any) -> Project:
    try:
        pid = int(project_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=404, detail="项目不存在") from None
    project = await db.get(Project, pid)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    allowed = allowed_project_ids(user)
    if allowed is not None and pid not in [int(x) for x in allowed]:
        raise HTTPException(status_code=404, detail="项目不存在")
    return project


async def _batch_or_404(db, user, batch_id: Any) -> RunBatch:
    try:
        bid = int(batch_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=404, detail="Batch not found") from None
    batch = await db.get(RunBatch, bid)
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch not found")
    allowed = allowed_project_ids(user)
    if allowed is not None and int(batch.project_id) not in [int(x) for x in allowed]:
        raise HTTPException(status_code=404, detail="Batch not found")
    return batch


def _int_list(value: Any, label: str, reasons: list[str]) -> list[int]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        reasons.append(f"{label} 必须是数组")
        return []
    out: list[int] = []
    for item in value:
        if isinstance(item, bool):
            reasons.append(f"{label} 含非法值 {item!r}")
            continue
        try:
            num = int(item)
        except (TypeError, ValueError):
            reasons.append(f"{label} 含非法值 {item!r}")
            continue
        if num not in out:
            out.append(num)
    return out


# ── 执行计划 ───────────────────────────────────────────────


async def build_execution_plan(
    db,
    user,
    project_id: int,
    *,
    case_ids: Any = None,
    environment_id: Any = None,
    concurrency: Any = None,
    shard_agents: Any = None,
    shard_count: Any = None,
    agent_names: Any = None,
    browser: str | None = None,
    session_reuse: Any = None,
    stop_on_error: Any = None,
    auto_retry: Any = None,
    environment_name: str | None = None,
) -> dict:
    """生成执行计划预览：只读，不创建批次、不写库。"""
    project = await _project_or_404(db, user, project_id)
    reasons: list[str] = []
    raw_case_ids = case_ids if case_ids is not None else []
    ids = _int_list(raw_case_ids, "case_ids", reasons)
    if not ids:
        reasons.append("未选择用例（case_ids 为空）")

    cases: list[TestCase] = []
    for cid in ids:
        tc = await crud_case.get_test_case(db, cid)
        if tc is None:
            reasons.append(f"用例 {cid} 不存在")
            continue
        if int(tc.project_id) != int(project.id):
            reasons.append(f"用例 {cid} 不属于项目 {project.id}")
            continue
        cases.append(tc)

    env: Environment | None = None
    env_id: int | None = None
    if environment_id is None or environment_id == "":
        reasons.append("未选择环境（environment_id）")
    else:
        try:
            env_id = int(environment_id)
        except (TypeError, ValueError):
            reasons.append("environment_id 必须是整数")
            env_id = None
        if env_id is not None:
            env = await db.get(Environment, env_id)
            if env is None:
                reasons.append(f"环境 {env_id} 不存在")
            elif int(env.project_id) != int(project.id):
                reasons.append(f"环境 {env_id} 不属于项目 {project.id}")
                env = None

    all_api = bool(cases) and all((c.case_kind or "functional") == "api" for c in cases)
    ui_count = sum(1 for c in cases if (c.case_kind or "functional") != "api")
    api_count = len(cases) - ui_count

    # 并发度：纯 API 批次生效；UI/混合批次固定 1
    settings = get_settings()
    configured_conc = int(getattr(settings, "batch_api_concurrency", 4) or 4)
    conc = max(1, min(32, configured_conc)) if all_api else 1
    if concurrency is not None:
        if isinstance(concurrency, bool) or not isinstance(concurrency, int) or not 1 <= concurrency <= 32:
            reasons.append("concurrency 必须在 1–32")
        elif all_api:
            conc = concurrency
        elif concurrency > 1:
            reasons.append("UI/混合批次不支持并发（仅纯接口批次可设置 concurrency）")

    # 浏览器
    browser_value = (str(browser).strip().lower() if browser else "") or (getattr(env, "browser", None) or "chromium")
    if browser_value not in BROWSERS:
        reasons.append(f"browser 非法: {browser!r}（可选 {'/'.join(BROWSERS)}）")
        browser_value = "chromium"

    # 分片客户端
    names_raw = shard_agents if shard_agents is not None else agent_names
    shard_names: list[str] = []
    if names_raw is not None:
        if not isinstance(names_raw, (list, tuple)):
            reasons.append("shard_agents 必须是数组")
        else:
            for item in names_raw:
                text = str(item or "").strip()
                if not text:
                    reasons.append("shard_agents 不能包含空客户端名")
                elif text not in shard_names:
                    shard_names.append(text)
            if shard_names and not 2 <= len(shard_names) <= 8:
                reasons.append("分片客户端数量必须在 2–8")
    shard_n = None
    if shard_count is not None:
        if isinstance(shard_count, bool) or not isinstance(shard_count, int):
            reasons.append("shard_count 必须是整数")
        elif not shard_names:
            reasons.append("shard_count 需配合 shard_agents 使用")
        elif not 2 <= shard_count <= 8:
            reasons.append("shard_count 必须在 2–8")
        elif shard_count != len(shard_names):
            reasons.append("shard_count 与 shard_agents 数量不一致")
        else:
            shard_n = shard_count
    elif shard_names:
        shard_n = len(shard_names)

    concurrency_value = conc
    estimated = 0
    if cases:
        if all_api:
            rounds = max(1, math.ceil(api_count / max(1, concurrency_value)))
            estimated = rounds * 3 + 2
        else:
            estimated = ui_count * 8 + api_count * 1 + 2
        if shard_names and all_api:
            estimated = max(2, math.ceil(estimated / max(1, len(shard_names))))

    risks: list[str] = []
    if all_api and api_count > 1 and concurrency_value > 1:
        risks.append(f"纯接口并发执行（并发 {concurrency_value}）")
    elif ui_count > 0:
        risks.append("含 UI/功能用例，批次按串行执行")
    if shard_names:
        risks.append(f"分片执行：{len(shard_names)} 个客户端（{', '.join(shard_names)}）")
    if session_reuse:
        risks.append("批次内复用会话（Cookie 共享）")
    if stop_on_error:
        risks.append("首个用例失败即停止")

    ok = not reasons
    env_label = getattr(env, "name", None) or environment_name or (f"#{env_id}" if env_id else "未选择")
    summary = (
        f"执行计划：{len(cases)} 条用例（接口 {api_count} / UI·功能 {ui_count}），"
        f"环境「{env_label}」，浏览器 {browser_value}，并发 {concurrency_value}"
        + (f"，分片 {len(shard_names)} 客户端" if shard_names else "")
        if ok
        else "执行计划未通过校验：" + "；".join(reasons)
    )
    return {
        "ok": ok,
        "summary": summary,
        "project_id": int(project.id),
        "case_ids": [int(c.id) for c in cases],
        "cases": [
            {"id": int(c.id), "name": c.name, "case_kind": (c.case_kind or "functional")}
            for c in cases
        ],
        "environment_id": int(env.id) if env is not None else env_id,
        "environment_name": getattr(env, "name", None) or environment_name or "",
        "browser": browser_value,
        "concurrency": concurrency_value,
        "shard_agents": shard_names,
        "shard_count": shard_n,
        "agent_names": shard_names,
        "session_reuse": bool(session_reuse) if session_reuse is not None else False,
        "stop_on_error": bool(stop_on_error) if stop_on_error is not None else False,
        "auto_retry": bool(auto_retry) if auto_retry is not None else False,
        "estimated_seconds": int(estimated),
        "risks": risks,
        "rationale": (
            f"共 {len(cases)} 条用例：接口 {api_count} 条、UI/功能 {ui_count} 条；"
            f"环境 {env_label}；浏览器 {browser_value}；"
            + (f"纯接口并发 {concurrency_value}" if all_api else "混合/UI 串行")
            + (f"；客户端分片 {len(shard_names)} 片" if shard_names else "")
        ),
        "reasons": reasons,
    }


# ── 启动 ───────────────────────────────────────────────────


async def start_execution(
    db,
    user,
    project_id: int,
    plan: dict,
    *,
    session_id: str | None = None,
) -> dict:
    """按计划启动批次；只调用一次 batch_run_cases，避免重复建批次。"""
    if not isinstance(plan, dict):
        raise HTTPException(status_code=422, detail="plan 必须是对象")
    validated = await build_execution_plan(
        db,
        user,
        project_id,
        case_ids=plan.get("case_ids"),
        environment_id=plan.get("environment_id"),
        concurrency=plan.get("concurrency"),
        shard_agents=plan.get("shard_agents") if plan.get("shard_agents") is not None else plan.get("agent_names"),
        shard_count=plan.get("shard_count"),
        browser=plan.get("browser"),
        session_reuse=plan.get("session_reuse"),
        stop_on_error=plan.get("stop_on_error"),
        auto_retry=plan.get("auto_retry"),
    )
    if not validated.get("ok"):
        raise HTTPException(
            status_code=400,
            detail="执行计划无效：" + "；".join(validated.get("reasons") or ["未知原因"]),
        )
    req_kwargs: dict[str, Any] = {
        "case_ids": validated["case_ids"],
        "environment_id": validated["environment_id"],
        "browser": validated["browser"],
        "session_reuse": bool(validated.get("session_reuse")),
        "stop_on_error": bool(validated.get("stop_on_error")),
        "source": "harness",
    }
    all_api = all((c["case_kind"] or "functional") == "api" for c in validated["cases"])
    if all_api:
        req_kwargs["concurrency"] = validated["concurrency"]
    if validated.get("shard_agents"):
        req_kwargs["shard_agents"] = list(validated["shard_agents"])
        req_kwargs["shard_count"] = validated.get("shard_count")
    from app.routers.testcase.execution._schemas import BatchRunRequest
    from app.routers.testcase.execution import _server as exec_server

    req = BatchRunRequest(**req_kwargs)
    result = await exec_server.batch_run_cases(req, BackgroundTasks(), user=user, db=db)
    batch_id = result.get("batch_id")
    if batch_id is None:
        raise HTTPException(status_code=500, detail="批次启动失败：未返回 batch_id")
    summary = (
        f"已启动批次 #{batch_id}：{len(validated['case_ids'])} 条用例，"
        f"环境「{validated.get('environment_name') or validated['environment_id']}」"
    )
    after = {
        "batch_id": batch_id,
        "case_ids": validated["case_ids"],
        "case_count": len(validated["case_ids"]),
        "environment_id": validated["environment_id"],
        "concurrency": validated["concurrency"],
        "source": "harness",
    }
    await record_change(
        db,
        project_id=int(validated["project_id"]),
        entity_type="batch",
        entity_id=str(batch_id),
        action="start",
        session_id=session_id,
        summary=summary,
        before=None,
        after=after,
        user_id=getattr(user, "id", None),
    )
    data = {
        **after,
        "status": result.get("status"),
        "total": result.get("total"),
        "plan": validated,
    }
    return {
        "ok": True,
        "summary": summary,
        "batch_id": batch_id,
        "plan": validated,
        "data": data,
    }


# ── 停止 / 重跑 ────────────────────────────────────────────


async def stop_execution(db, user, batch_id: int, *, session_id: str | None = None) -> dict:
    batch = await _batch_or_404(db, user, batch_id)
    if batch.status not in ("running", "paused"):
        raise HTTPException(status_code=409, detail=f"仅 running/paused 可停止，当前为 {batch.status}")
    before_status = batch.status
    result = await stop_batch_core(db, batch)
    summary = f"已停止批次 #{batch.id}（取消 {result.get('cancelled_runs', 0)} 条未完成 run）"
    await record_change(
        db,
        project_id=batch.project_id,
        entity_type="batch",
        entity_id=str(batch.id),
        action="stop",
        session_id=session_id,
        summary=summary,
        before={"status": before_status},
        after={"status": "cancelled", "cancelled_runs": result.get("cancelled_runs", 0)},
        user_id=getattr(user, "id", None),
    )
    data = {"batch_id": batch.id, "status": "cancelled", "cancelled_runs": result.get("cancelled_runs", 0)}
    return {
        "ok": True,
        "summary": summary,
        "batch_id": batch.id,
        "status": "cancelled",
        "data": data,
    }


async def retry_failed_execution(db, user, batch_id: int, *, session_id: str | None = None) -> dict:
    from app.services.batch_rerun import create_rerun_batch

    batch = await _batch_or_404(db, user, batch_id)
    created = await create_rerun_batch(
        db,
        batch,
        triggered_by=getattr(user, "username", None),
        user_id=getattr(user, "id", None),
    )
    new_batch = created.get("batch")
    if new_batch is None:
        return {
            "ok": False,
            "summary": f"批次 #{batch.id} 没有可重跑的失败用例",
            "batch_id": None,
            "parent_batch_id": batch.id,
            "data": {"parent_batch_id": batch.id, "batch_id": None, "total": 0},
        }
    summary = f"已为批次 #{batch.id} 创建失败重跑批次 #{new_batch.id}（{created.get('total', 0)} 条）"
    await record_change(
        db,
        project_id=batch.project_id,
        entity_type="batch",
        entity_id=str(new_batch.id),
        action="retry",
        session_id=session_id,
        summary=summary,
        before=None,
        after={
            "batch_id": new_batch.id,
            "parent_batch_id": batch.id,
            "case_ids": created.get("case_ids") or [],
            "total": created.get("total", 0),
        },
        user_id=getattr(user, "id", None),
    )
    data = {
        "parent_batch_id": batch.id,
        "batch_id": new_batch.id,
        "case_ids": created.get("case_ids") or [],
        "total": created.get("total", 0),
        "truncated": created.get("truncated", 0),
    }
    return {
        "ok": True,
        "summary": summary,
        "parent_batch_id": batch.id,
        "batch_id": new_batch.id,
        "data": data,
    }


async def preview_stop_execution(db, user, batch_id: int) -> dict:
    """停止批次预演：只校验权限/状态，不写库、不发停止信号。"""
    batch = await _batch_or_404(db, user, batch_id)
    if batch.status not in ("running", "paused"):
        raise HTTPException(status_code=409, detail=f"仅 running/paused 可停止，当前为 {batch.status}")
    return {
        "ok": True,
        "summary": f"预演停止批次 #{batch.id}（当前 {batch.status}，{batch.total_cases} 条用例）",
        "data": {
            "entity_type": "batch",
            "entity_id": batch.id,
            "action": "stop",
            "project_id": batch.project_id,
            "before": {"status": batch.status, "name": batch.name},
            "after": {"status": "cancelled"},
            "changes": [{"action": "stop", "batch_id": batch.id, "before": batch.status, "after": "cancelled"}],
        },
    }


async def preview_retry_failed_execution(db, user, batch_id: int) -> dict:
    """失败重跑预演：统计可重跑的失败用例数，不建批次。"""
    batch = await _batch_or_404(db, user, batch_id)
    rows = (
        await db.execute(
            select(TestRun.case_id).where(TestRun.batch_id == batch.id, TestRun.status == "failed")
        )
    ).scalars().all()
    case_ids = list(dict.fromkeys(int(cid) for cid in rows if cid))
    if not case_ids:
        return {
            "ok": False,
            "summary": f"批次 #{batch.id} 没有可重跑的失败用例",
            "data": {"entity_type": "batch", "entity_id": batch.id, "action": "retry", "batch_id": batch.id, "failed_cases": 0},
        }
    return {
        "ok": True,
        "summary": f"预演重跑批次 #{batch.id} 的 {len(case_ids)} 个失败用例",
        "data": {
            "entity_type": "batch",
            "entity_id": batch.id,
            "action": "retry",
            "project_id": batch.project_id,
            "before": {"batch_id": batch.id, "failed_cases": len(case_ids)},
            "after": {"parent_batch_id": batch.id, "failed_cases": len(case_ids)},
            "changes": [
                {"action": "retry", "parent_batch_id": batch.id, "case_ids": case_ids, "case_count": len(case_ids)}
            ],
        },
    }


# ── 批次列表 / 资源状态 ────────────────────────────────────


async def list_batches(
    db,
    user,
    *,
    project_id: int | None = None,
    status: str | None = None,
    page: int = 1,
    size: int = 20,
) -> dict:
    allowed = allowed_project_ids(user)
    filters = []
    if project_id is not None:
        project = await _project_or_404(db, user, project_id)
        filters.append(RunBatch.project_id == project.id)
    elif allowed is not None:
        filters.append(RunBatch.project_id.in_([int(x) for x in allowed]))
    if status:
        filters.append(RunBatch.status == str(status).strip())
    try:
        page = max(1, int(page))
        size = max(1, min(100, int(size)))
    except (TypeError, ValueError):
        page, size = 1, 20

    total = (
        await db.execute(select(func.count(RunBatch.id)).where(*filters))
    ).scalar_one()
    rows = (
        await db.execute(
            select(RunBatch)
            .where(*filters)
            .order_by(RunBatch.created_at.desc(), RunBatch.id.desc())
            .offset((page - 1) * size)
            .limit(size)
        )
    ).scalars().all()
    items = [
        {
            "id": b.id,
            "project_id": b.project_id,
            "name": b.name or f"批次 #{b.id}",
            "status": b.status,
            "total_cases": b.total_cases,
            "passed": b.passed,
            "failed": b.failed,
            "source": getattr(b, "source", None),
            "source_id": getattr(b, "source_id", None),
            "auto_retry": bool(getattr(b, "auto_retry", False)),
            "failure_summary": getattr(b, "failure_summary", None),
            "created_at": b.created_at.isoformat() if b.created_at else None,
            "started_at": b.started_at.isoformat() if getattr(b, "started_at", None) else None,
            "finished_at": b.finished_at.isoformat() if getattr(b, "finished_at", None) else None,
        }
        for b in rows
    ]
    return {
        "ok": True,
        "summary": f"共 {total} 个批次（第 {page} 页，每页 {size} 条）",
        "data": {"items": items, "total": int(total), "page": page, "size": size},
    }


def _aware(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz_now().tzinfo)
    return dt


async def resource_status(db, user, project_id: int | None = None) -> dict:
    """读取真实运行资源：Worker 心跳、本地浏览器池、在线客户端、队列与 running run。"""
    if project_id is not None:
        await _project_or_404(db, user, project_id)

    settings = get_settings()
    stale_after_s = int(getattr(settings, "worker_lease_sec", 40) or 40)
    now = tz_now()
    worker_rows = (
        await db.execute(select(WorkerHeartbeat))
    ).scalars().all()
    workers_total = len(worker_rows)
    workers_online = 0
    for row in worker_rows:
        hb = _aware(row.heartbeat_at)
        if getattr(row, "status", "live") != "dead" and hb is not None:
            if (now - hb).total_seconds() <= stale_after_s:
                workers_online += 1

    online_agents: list[Any] = []
    try:
        from agent.manager import agent_manager

        online_agents = list(await agent_manager.get_online_agents())
    except Exception:  # noqa: BLE001 - agent 管理器不可用时按 0 在线
        logger.debug("读取在线客户端失败", exc_info=True)

    from core.browser_pool import BrowserPool

    local_browsers = len(getattr(BrowserPool, "_instances", {}) or {})
    browsers_total = local_browsers + len(online_agents)

    run_filters = [
        TestRun.status == "running",
        or_(TestCase.case_kind.is_(None), TestCase.case_kind != "api"),
    ]
    if project_id is not None:
        run_filters.append(RunBatch.project_id == int(project_id))
    browsers_busy = (
        await db.execute(
            select(func.count(TestRun.id))
            .join(RunBatch, TestRun.batch_id == RunBatch.id)
            .outerjoin(TestCase, TestRun.case_id == TestCase.id)
            .where(*run_filters)
        )
    ).scalar_one()

    queue_rows = (
        await db.execute(
            select(QueuedJob.status, func.count(QueuedJob.id)).group_by(QueuedJob.status)
        )
    ).all()
    queue_counts = {str(k): int(v) for k, v in queue_rows}
    data = {
        "project_id": int(project_id) if project_id is not None else None,
        "workers_online": workers_online,
        "workers_total": workers_total,
        "browsers_busy": int(browsers_busy or 0),
        "browsers_total": browsers_total,
        "queue_running": queue_counts.get("running", 0),
        "queue_queued": queue_counts.get("queued", 0),
        "stale_after_s": stale_after_s,
        "online_agents": len(online_agents),
        "local_browsers": local_browsers,
    }
    return {
        "ok": True,
        "summary": (
            f"Worker {workers_online}/{workers_total} 在线；浏览器 {data['browsers_busy']}/{browsers_total} 忙；"
            f"队列 running {data['queue_running']} / queued {data['queue_queued']}"
        ),
        "data": data,
    }
