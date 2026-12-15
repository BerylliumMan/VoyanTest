"""062：运行指标（JSON + Prometheus 文本）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db_models
from app.auth import get_current_user
from app.config import get_settings
from app.database import get_async_db

router = APIRouter(tags=["指标"])


async def _collect(db: AsyncSession) -> dict:
    batch_rows = (await db.execute(
        select(db_models.RunBatch.status, func.count()).group_by(db_models.RunBatch.status)
    )).all()
    run_rows = (await db.execute(
        select(db_models.TestRun.status, func.count()).group_by(db_models.TestRun.status)
    )).all()
    from datetime import timedelta

    from app.tz import now as tz_now

    lease_cutoff = tz_now() - timedelta(seconds=40)
    workers = await db.scalar(select(func.count(db_models.WorkerHeartbeat.id)).where(
        db_models.WorkerHeartbeat.status == "live",
        db_models.WorkerHeartbeat.heartbeat_at >= lease_cutoff,
    ))
    queued = await db.scalar(select(func.count(db_models.QueuedJob.id)).where(
        db_models.QueuedJob.status == "queued"
    ))
    running_jobs = await db.scalar(select(func.count(db_models.QueuedJob.id)).where(
        db_models.QueuedJob.status == "running"
    ))
    from core.browser_pool import BrowserPool

    return {
        "batches": {str(k): int(v) for k, v in batch_rows},
        "runs": {str(k): int(v) for k, v in run_rows},
        "workers_live": int(workers or 0),
        "queue": {"queued": int(queued or 0), "running": int(running_jobs or 0)},
        "browser_instances": len(getattr(BrowserPool, "_instances", {}) or {}),
    }


@router.get("/api/metrics")
async def metrics_json(user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)) -> dict:
    if not getattr(get_settings(), "metrics_enabled", True):
        return {"enabled": False}
    return await _collect(db)


@router.get("/api/nodes")
async def nodes_json(user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)) -> dict:
    """062：最小节点池视图（worker 心跳 + 浏览器实例 + 队列）。"""
    from datetime import timedelta

    from app.tz import now as tz_now

    rows = (await db.execute(
        select(db_models.WorkerHeartbeat).order_by(db_models.WorkerHeartbeat.heartbeat_at.desc())
    )).scalars().all()
    cutoff = tz_now() - timedelta(seconds=40)
    nodes = []
    for row in rows:
        hb = row.heartbeat_at
        if hb is not None and hb.tzinfo is None:
            hb = hb.replace(tzinfo=tz_now().tzinfo)
        nodes.append({
            "worker_id": row.worker_id,
            "hostname": row.hostname,
            "pid": row.pid,
            "status": "live" if hb and hb >= cutoff else "stale",
            "heartbeat_at": hb.isoformat() if hb else None,
        })
    from core.browser_pool import BrowserPool

    # 075：在线客户端按 node 聚合（一个节点可跑多个浏览器实例）
    from agent.manager import agent_manager

    agent_nodes: dict[str, dict] = {}
    try:
        for agent in await agent_manager.get_online_agents():
            node = agent.node_name or agent.hostname or agent.name
            item = agent_nodes.setdefault(node, {
                "node_name": node,
                "hostname": agent.hostname,
                "version": agent.version,
                "labels": set(),
                "instances": [],
                "resources": agent.resources or {},
            })
            item["instances"].append(agent.name)
            item["labels"].update(agent.labels or [])
            if agent.resources:
                item["resources"] = agent.resources
    except Exception:  # noqa: BLE001
        agent_nodes = {}
    for item in agent_nodes.values():
        item["labels"] = sorted(item["labels"])
        item["instance_count"] = len(item["instances"])

    return {
        "nodes": nodes,
        "agent_nodes": sorted(agent_nodes.values(), key=lambda x: x["node_name"]),
        "browser_instances": len(getattr(BrowserPool, "_instances", {}) or {}),
    }


@router.get("/metrics", response_class=PlainTextResponse)
async def metrics_prometheus(user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)) -> str:
    data = await _collect(db)
    lines = []
    for status, count in data["batches"].items():
        lines.append(f'voyantest_batches{{status="{status}"}} {count}')
    for status, count in data["runs"].items():
        lines.append(f'voyantest_runs{{status="{status}"}} {count}')
    lines.append(f'voyantest_workers_live {data["workers_live"]}')
    lines.append(f'voyantest_queue_queued {data["queue"]["queued"]}')
    lines.append(f'voyantest_queue_running {data["queue"]["running"]}')
    lines.append(f'voyantest_browser_instances {data["browser_instances"]}')
    return "\n".join(lines) + "\n"
