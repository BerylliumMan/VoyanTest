"""
测试报告 API 路由
提供测试统计、趋势分析、报告查询等功能
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from fastapi import APIRouter, HTTPException, Depends
from fastapi.responses import HTMLResponse, JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import SQLAlchemyError
from datetime import datetime
from app.tz import now as tz_now
from typing import List, Optional
from pydantic import BaseModel, Field

from ..database import get_async_db
from ..auth import require_admin, get_current_user, get_user_project_filter
from .. import crud
from .. import db_models
from ..services import ReportService
from ..services.report import BatchNotFound, ProjectAccessDenied
from ..services.report_html import render_batch_report_html

logger = logging.getLogger(__name__)


class BatchUpdate(BaseModel):
    """Request body for updating a batch name."""
    name: str = Field(..., min_length=1, max_length=200, description="New batch name")


# 允许的报告根目录（路径穿越防护）
_REPORTS_ROOT = Path(os.path.abspath("reports"))


def _read_json(path: Path) -> dict:
    """同步读取并解析 JSON 文件，供 asyncio.to_thread 使用。"""
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _safe_report_path(report_path: str | None) -> Path | None:
    """校验并规范化报告路径，防止路径穿越攻击。"""
    if not report_path:
        return None
    resolved = Path(os.path.abspath(report_path))
    if not str(resolved).startswith(str(_REPORTS_ROOT)):
        logger.warning("路径穿越尝试: %s", report_path)
        return None
    return resolved if resolved.exists() else None


router = APIRouter(
    prefix="/api/reports",
    tags=["测试报告"]
)


# ==================== Pydantic 模型 ====================

class TestStatistics(BaseModel):
    """测试统计"""
    total_cases: int = Field(..., description="总用例数")
    total_runs: int = Field(..., description="总执行次数")
    today_runs: int = Field(0, description="今日执行次数")
    passed: int = Field(..., description="通过次数")
    failed: int = Field(..., description="失败次数")
    skipped: int = Field(..., description="跳过次数")
    pass_rate: float = Field(..., description="通过率")
    success_rate: float = Field(..., description="成功率（同 pass_rate）")
    avg_duration: float = Field(..., description="平均执行时长(秒)")


class TrendDataPoint(BaseModel):
    """趋势数据点"""
    date: str = Field(..., description="日期")
    passed: int = Field(..., description="通过数")
    failed: int = Field(..., description="失败数")
    skipped: int = Field(..., description="跳过数")
    total: int = Field(..., description="总数")
    pass_rate: float = Field(..., description="通过率")


class TestTrend(BaseModel):
    """测试趋势"""
    period: str = Field(..., description="周期")
    data: List[TrendDataPoint] = Field(..., description="趋势数据")


class ReportSummary(BaseModel):
    """报告摘要"""
    statistics: TestStatistics = Field(..., description="统计信息")
    trends: TestTrend = Field(..., description="趋势信息")
    recent_runs: List[dict] = Field(..., description="最近执行")


class RunDetail(BaseModel):
    """执行详情"""
    run_id: int = Field(..., description="执行ID")
    case_id: int = Field(..., description="用例ID")
    case_name: str = Field(..., description="用例名称")
    status: str = Field(..., description="状态")
    start_time: Optional[datetime] = Field(None, description="开始时间（pending 时为 null）")
    end_time: Optional[datetime] = Field(None, description="结束时间（pending/running 时为 null）")
    duration: float = Field(..., description="执行时长")
    report_path: Optional[str] = Field(None, description="报告路径")
    log_path: Optional[str] = Field(None, description="日志路径")


# ==================== API 路由 ====================

@router.get("/statistics", response_model=TestStatistics)
async def get_test_statistics(
    project_id: Optional[int] = None,
    days: int = 30,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db)
) -> TestStatistics:
    """获取测试统计信息（基于批次）"""
    try:
        data = await ReportService.get_statistics(db, project_id, days, user)
    except ProjectAccessDenied as e:
        raise HTTPException(status_code=404, detail=str(e))
    return TestStatistics(**data)


@router.get("/trends", response_model=TestTrend)
async def get_test_trends(
    project_id: Optional[int] = None,
    days: int = 30,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db)
) -> TestTrend:
    """获取测试趋势数据（基于批次）"""
    try:
        data = await ReportService.get_trends(db, project_id, days, user)
    except ProjectAccessDenied as e:
        raise HTTPException(status_code=404, detail=str(e))
    return TestTrend(
        period=data["period"],
        data=[TrendDataPoint(**point) for point in data["data"]],
    )


@router.get("/summary", response_model=ReportSummary)
async def get_report_summary(
    project_id: Optional[int] = None,
    days: int = 30,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db)
) -> ReportSummary:
    """
    获取报告摘要（统计 + 趋势 + 最近执行）
    """
    try:
        statistics_data = await ReportService.get_statistics(db, project_id, days, user)
        trends_data = await ReportService.get_trends(db, project_id, days, user)
    except ProjectAccessDenied as e:
        raise HTTPException(status_code=404, detail=str(e))

    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and project_id and project_id not in allowed_ids:
        raise HTTPException(status_code=404, detail="Project not found")

    recent_rows = await crud.list_recent_runs(
        db,
        limit=10,
        project_id=project_id,
        allowed_ids=allowed_ids,
    )

    recent_runs = []
    for run, case_name in recent_rows:
        recent_runs.append({
            "run_id": run.id,
            "case_id": run.case_id,
            "case_name": case_name,
            "status": run.status,
            "start_time": run.start_time.isoformat() if run.start_time else None,
            "duration": run.duration
        })

    return ReportSummary(
        statistics=TestStatistics(**statistics_data),
        trends=TestTrend(
            period=trends_data["period"],
            data=[TrendDataPoint(**point) for point in trends_data["data"]],
        ),
        recent_runs=recent_runs
    )


@router.get("/runs/{run_id}")
async def get_run_detail(run_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)) -> dict:
    """
    获取单次执行详情，包含步骤数据（从 report JSON 读取）。
    """
    result = await crud.get_run_detail_with_case(db, run_id)
    if not result:
        raise HTTPException(status_code=404, detail="执行记录不存在")

    run, case_name, case_project_id = result

    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and case_project_id not in allowed_ids:
        raise HTTPException(status_code=404, detail="执行记录不存在")

    response = {
        "run_id": run.id,
        "case_id": run.case_id,
        "case_name": case_name,
        "case_kind": (await db.get(db_models.TestCase, run.case_id)).case_kind if run.case_id else None,
        "execution_mode": run.execution_mode,
        "status": run.status,
        "start_time": run.start_time.isoformat() if run.start_time else None,
        "end_time": run.end_time.isoformat() if run.end_time else None,
        "duration": run.duration,
        "report_path": run.report_path,
        "log_path": run.log_path,
        "steps": []
    }

    # 从 report JSON 文件加载步骤数据（含路径穿越防护）
    safe_path = _safe_report_path(run.report_path)
    if safe_path:
        try:
            report_data = await asyncio.to_thread(_read_json, safe_path)
            response["steps"] = report_data.get("steps", [])
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            # 文件 I/O / JSON 损坏 / 编码错误都降级为空 steps
            logger.warning("无法加载报告 JSON 文件: %s", run.report_path, exc_info=True)

    # fallback: 从 run_logs 加载步骤（AI Agent 执行路径不写 report.json）
    if not response["steps"]:
        try:
            from sqlalchemy import select as _sl
            from app.db_models import RunLog
            r = await db.execute(
                _sl(RunLog).where(RunLog.run_id == run.id).order_by(RunLog.id)
            )
            response["steps"] = _steps_from_run_log_rows(r.scalars().all())
        except Exception:
            logger.warning("无法从 run_logs 加载步骤: run=%d", run.id, exc_info=True)

    return response


async def _load_run_for_user(db: AsyncSession, run_id: int, user) -> db_models.TestRun:
    result = await crud.get_run_detail_with_case(db, run_id)
    if not result:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    run, _case_name, project_id = result
    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and project_id not in allowed_ids:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    return run


@router.get("/runs/{run_id}/evidence")
async def download_run_evidence(
    run_id: int,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """075：下载单次运行的证据包（截图/视频/日志/manifest）。"""
    run = await _load_run_for_user(db, run_id, user)
    import io
    import zipfile

    report_path = (getattr(run, "report_path", None) or "").strip()
    base_dir = Path(report_path).parent if report_path else None
    # UI 服务端执行的日志里带截图路径（reports/agent_xxx/screenshots/*.png），据此定位证据目录
    if base_dir is None or not base_dir.is_dir():
        from sqlalchemy import select as _select

        shot = (await db.execute(
            _select(db_models.RunLog.screenshot_path)
            .where(db_models.RunLog.run_id == run_id, db_models.RunLog.screenshot_path.isnot(None))
            .limit(1)
        )).scalar()
        if shot:
            candidate = Path(str(shot)).parent.parent
            if candidate.is_dir():
                base_dir = candidate
    if base_dir is None or not base_dir.is_dir():
        candidates = sorted(Path("reports").glob(f"run_{run_id}_*")) if Path("reports").is_dir() else []
        base_dir = candidates[-1] if candidates else None
    if base_dir is None or not base_dir.is_dir():
        raise HTTPException(status_code=404, detail="该运行没有可用的证据文件")

    manifest = {
        "run_id": run.id,
        "case_id": run.case_id,
        "batch_id": run.batch_id,
        "status": run.status,
        "failure_kind": getattr(run, "failure_kind", None),
        "failure_reason": getattr(run, "failure_reason", None),
        "start_time": run.start_time.isoformat() if run.start_time else None,
        "end_time": run.end_time.isoformat() if run.end_time else None,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for file in sorted(base_dir.rglob("*")):
            if file.is_file():
                zf.write(file, file.relative_to(base_dir).as_posix())
    buf.seek(0)
    headers = {"Content-Disposition": f'attachment; filename="run-{run.id}-evidence.zip"'}
    return Response(content=buf.getvalue(), media_type="application/zip", headers=headers)


def _harness_artifacts(run) -> Path | None:
    """084：Harness 批次执行会把 report.json/trace.jsonl 写在 harness_* 目录。"""
    safe_path = _safe_report_path(getattr(run, "report_path", None))
    if safe_path is None:
        return None
    parent = safe_path.parent
    if not parent.name.startswith("harness_"):
        return None
    return parent


def _harness_run_id_from(run) -> str | None:
    report = _harness_artifacts(run)
    if report is None:
        return None
    report_json = report / "report.json"
    try:
        data = _read_json(report_json)
        rid = data.get("run_id")
        if rid:
            return str(rid)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        pass
    trace_file = report / "trace.jsonl"
    try:
        with open(trace_file, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    evt = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if evt.get("run_id"):
                    return str(evt["run_id"])
        return None
    except OSError:
        return None


def _read_harness_trace(directory: Path, limit: int = 500) -> list[dict]:
    trace_file = directory / "trace.jsonl"
    events: list[dict] = []
    try:
        with open(trace_file, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return events[-limit:]


@router.get("/runs/{run_id}/harness")
async def get_run_harness_trace(
    run_id: int,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """Harness 执行内核：返回该 TestRun 对应的 Trace 与审批状态。"""
    run = await _load_run_for_user(db, run_id, user)
    directory = _harness_artifacts(run)
    if directory is None:
        return {"available": False, "trace": [], "approval": None}
    harness_run_id = _harness_run_id_from(run)
    approval = None
    if harness_run_id:
        try:
            from core.harness import approval as harness_approval

            req = harness_approval.get_request(harness_run_id)
            approval = req.to_dict() if req is not None else None
        except Exception:  # noqa: BLE001
            logger.debug("读取 Harness 审批状态失败 run=%s", run_id, exc_info=True)
    return {
        "available": True,
        "harness_run_id": harness_run_id,
        "trace": _read_harness_trace(directory),
        "approval": approval,
    }


class HarnessApprovalRequest(BaseModel):
    approved: bool
    comment: str = ""


@router.post("/runs/{run_id}/harness-approval")
async def decide_run_harness_approval(
    run_id: int,
    body: HarnessApprovalRequest,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """Harness 审批：从报告页直接批准/拒绝批次内等待中的高风险步骤。"""
    run = await _load_run_for_user(db, run_id, user)
    harness_run_id = _harness_run_id_from(run)
    if not harness_run_id:
        raise HTTPException(status_code=404, detail="该运行不是 Harness 执行")
    try:
        from core.harness import approval as harness_approval

        req = harness_approval.decide(
            harness_run_id,
            approved=bool(body.approved),
            user_id=getattr(user, "id", None),
            comment=body.comment or ("报告页批准" if body.approved else "报告页拒绝"),
        )
    except Exception:  # noqa: BLE001
        logger.warning("Harness 审批失败 run=%s", run_id, exc_info=True)
        raise HTTPException(status_code=500, detail="审批失败")
    if req is None:
        raise HTTPException(status_code=404, detail="没有待审批的步骤")
    return {"ok": True, "approval": req.to_dict()}


@router.get("/runs/{run_id}/diagnosis")
async def diagnose_failed_run(
    run_id: int,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """066：结构化 AI 失败诊断（只读）。"""
    run = await _load_run_for_user(db, run_id, user)
    from app.services.failure_diagnosis import diagnose_run

    return await diagnose_run(run)


@router.get("/runs/{run_id}/self-heal")
async def analyze_run_self_heal(
    run_id: int,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """052：只读分析单次失败的可自愈性（不修改数据）。"""
    run = await _load_run_for_user(db, run_id, user)
    from app.services.self_heal import analyze_run

    return await analyze_run(db, run)


@router.post("/runs/{run_id}/self-heal")
async def run_self_heal(
    run_id: int,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """052：手动触发定位器自愈（清理学习定位器 + 一次重跑）。"""
    run = await _load_run_for_user(db, run_id, user)
    if str(run.status or "") != "failed":
        raise HTTPException(status_code=409, detail="仅失败用例可自愈")
    from app.services.self_heal import trigger_self_heal

    payload = await trigger_self_heal(
        db,
        run,
        user_id=getattr(user, "id", None),
        triggered_by=getattr(user, "username", None),
    )
    if not payload.get("can_auto_heal"):
        raise HTTPException(status_code=409, detail="该失败没有可清理的学习定位器")
    if not payload.get("retry_batch_id"):
        raise HTTPException(status_code=409, detail="自愈重跑批次创建失败")
    return payload


@router.get("/runs")
async def list_runs(
    project_id: Optional[int] = None,
    status: Optional[str] = None,
    page: int = 1,
    size: int = 20,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db)
) -> dict:
    """
    获取执行记录列表
    """
    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and project_id and project_id not in allowed_ids:
        raise HTTPException(status_code=404, detail="Project not found")

    result = await crud.list_runs_with_case(
        db,
        project_id=project_id,
        status=status,
        allowed_ids=allowed_ids,
        page=page,
        size=size,
    )

    items = []
    for row in result["items"]:
        run, case_name = row[0], row[1]
        case_kind = row[2] if len(row) > 2 else None
        items.append({
            "run_id": run.id,
            "case_id": run.case_id,
            "case_name": case_name,
            "case_kind": case_kind,
            "status": run.status,
            "start_time": run.start_time.isoformat() if run.start_time else None,
            "duration": run.duration
        })

    return {
        "total": result["total"],
        "page": page,
        "size": size,
        "items": items
    }


# ==================== 批次报告 API ====================

@router.get("/batches")
async def list_batches(
    project_id: Optional[int] = None,
    status: Optional[str] = None,
    page: int = 1,
    size: int = 20,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db)
) -> dict:
    """获取运行批次列表（分页）"""
    try:
        return await ReportService.get_batches(db, project_id, page, size, user, status=status)
    except ProjectAccessDenied as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/batches/{batch_id}")
async def get_batch_detail(batch_id: int, dataset_group: int | None = None, failure_kind: str | None = None, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)) -> dict:
    """获取批次详情，包含所有用例运行结果"""
    batch = await crud.get_run_batch(db, batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and batch.project_id not in allowed_ids:
        raise HTTPException(status_code=404, detail="Batch not found")

    # 动态计算状态
    await crud._compute_batch_status(db, batch)

    project = await crud.get_project(db, batch.project_id)
    project_name = project.name if project else ""
    parent_batch_name = None
    parent_id = getattr(batch, "parent_batch_id", None)
    if parent_id:
        from app import db_models  # 031（US5）：本模块未在顶部导入聚合模型，按需局部导入

        parent = await db.get(db_models.RunBatch, parent_id)
        if parent is not None:
            parent_batch_name = parent.name or f"批次 #{parent_id}"

    related = await crud.get_batch_detail_with_related(db, batch_id)
    runs = related["runs"]
    cases = related["cases"]
    if dataset_group is not None:
        runs = [r for r in runs if getattr(r, "dataset_group", None) == dataset_group]
    if failure_kind:
        _wanted = str(failure_kind).strip()
        runs = [
            r for r in runs
            if (getattr(r, "failure_kind", None) or "unknown") == _wanted
        ]

    # 032-fix：历史批次 started_at 可能为空（旧版客户端链路未写入）——
    # 回退到最早一条用例的 start_time，保证报告「开始时间」恒有值
    _batch_started_at = batch.started_at
    if _batch_started_at is None:
        _run_starts = [r.start_time for r in runs if getattr(r, "start_time", None)]
        if _run_starts:
            _batch_started_at = min(_run_starts)

    runs_data = []
    for run in runs:
        case = cases.get(run.case_id) if run.case_id else None
        case_name = (case.name if case else None) or getattr(run, "display_name", None) or "自定义请求"

        run_info = {
            "run_id": run.id,
            "case_id": run.case_id,
            "case_name": case_name,
            "case_kind": (case.case_kind if case else None),
            "execution_mode": run.execution_mode,
            "status": run.status,
            "duration": run.duration,
            "started_at": run.start_time.isoformat() if run.start_time else None,
            "finished_at": run.end_time.isoformat() if run.end_time else None,
            "dataset_group": getattr(run, "dataset_group", None),
            "dataset_row": getattr(run, "dataset_row", None),
            # 049：失败分类（历史数据为 None，前端展示「未知」）
            "failure_kind": getattr(run, "failure_kind", None),
            "failure_reason": getattr(run, "failure_reason", None),
            # 051：并行执行观测字段
            "worker_label": getattr(run, "worker_label", None),
            "shard_index": getattr(run, "shard_index", None),
            # 054：视觉基线对比结果
            "visual_diff": getattr(run, "visual_diff", None),
            "steps": [],
        }

        # 从 report.json 读取步骤数据（含路径穿越防护）
        safe_path = _safe_report_path(run.report_path)
        steps_loaded = False
        if safe_path:
            try:
                report_data = await asyncio.to_thread(_read_json, safe_path)
                run_info["steps"] = report_data.get("steps", [])
                steps_loaded = bool(run_info["steps"])
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                logger.warning("无法加载批次报告 JSON 文件: %s", run.report_path, exc_info=True)

        # fallback: 从 run_logs 加载步骤（AI Agent / 客户端执行路径不写 report.json）
        if not steps_loaded:
            run_info["steps"] = await _fallback_steps_from_run_logs(db, run.id)

        runs_data.append(run_info)

    return {
        "id": batch.id,
        "name": batch.name or batch.created_at.strftime("%Y-%m-%d %H:%M") if batch.created_at else "",
        "project_id": batch.project_id,
        "project_name": project_name,
        "status": batch.status,
        "total_cases": batch.total_cases,
        "passed": batch.passed,
        "failed": batch.failed,
        "dataset_total": getattr(batch, "dataset_total", None),
        "quarantined_count": getattr(batch, "quarantined_count", 0) or 0,
        "source": getattr(batch, "source", None),
        "source_id": getattr(batch, "source_id", None),
        "created_at": batch.created_at.isoformat() if batch.created_at else None,
        "started_at": _batch_started_at.isoformat() if _batch_started_at else None,
        "finished_at": batch.finished_at.isoformat() if batch.finished_at else None,
        # 031（US5）：仅失败重跑来源批次（报告页互跳）
        "parent_batch_id": getattr(batch, "parent_batch_id", None),
        "parent_batch_name": parent_batch_name,
        # 049：自动重试标记与分类摘要
        "auto_retry": bool(getattr(batch, "auto_retry", False)),
        "failure_summary": getattr(batch, "failure_summary", None),
        # 051：并行/分片观测字段
        "parallelism": getattr(batch, "parallelism", None),
        "owner_worker_id": getattr(batch, "owner_worker_id", None),
        "shard_count": getattr(batch, "shard_count", None),
        "shard_plan": getattr(batch, "shard_plan", None),
        # 074：批次级网络模拟档位（报告回显）
        "network_profile": getattr(batch, "network_profile", None),
        # 075：批次级登录态（报告回显）
        "storage_state_id": getattr(batch, "storage_state_id", None),
        # 076：浏览器/设备矩阵回显
        "browser": getattr(batch, "browser", None),
        "device_profile": getattr(batch, "device_profile", None),
        "runs": runs_data,
    }


@router.get("/batches/{batch_id}/failure-summary")
async def get_batch_failure_summary(
    batch_id: int,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """049：批次失败分类汇总 + 自动重试批次信息。

    历史批次（无 failure_kind）按 unknown 统计，不报错。
    """
    from sqlalchemy import select

    from app import db_models as _models
    from app.services.failure_triage import summarize_runs

    batch = await _get_batch_for_user(batch_id, user, db)
    if batch is None:
        raise HTTPException(status_code=404, detail="批次不存在")

    rows = (
        await db.execute(
            select(_models.TestRun).where(_models.TestRun.batch_id == batch_id)
        )
    ).scalars().all()
    summary = summarize_runs(rows)

    retry = (
        await db.execute(
            select(_models.RunBatch)
            .where(
                _models.RunBatch.parent_batch_id == batch_id,
                _models.RunBatch.auto_retry.is_(True),
            )
            .order_by(_models.RunBatch.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    return {
        "batch_id": batch_id,
        **summary,
        "auto_retry": bool(getattr(batch, "auto_retry", False)),
        "retry_batch_id": retry.id if retry is not None else None,
        "retry_batch_status": retry.status if retry is not None else None,
        "retry_batch_name": retry.name if retry is not None else None,
    }


def _steps_from_run_log_rows(rows) -> list[dict]:
    """run_logs → 步骤行（2026-10-10 修复）。

    - 大小写不敏感：库中 level 为 "INFO"/"ERROR"（大写）与 "warning"（小写）混用，
      此前 ``lg.level in ("info", ...)`` 把 INFO 摘要行渲染成"失败步骤"（用户实测：
      批次 483 详情"两个步骤都失败但结果通过"）；
    - warning 等运行级信息（console 证据汇总行）→ status="info" 信息徽标，
      不再误显示为失败。
    """
    steps: list[dict] = []
    for lg in rows:
        lv = str(lg.level or "").strip().lower()
        if lv in ("info", "success", "passed"):
            success, status = True, None
        elif lv in ("error", "critical", "failed"):
            success, status = False, None
        else:
            success, status = None, "info"
        steps.append(
            {
                "step_number": lg.step_id or len(steps) + 1,
                "success": success,
                "status": status,
                "level": lg.level,
                "description": lg.message,
                "screenshot_path": lg.screenshot_path,
            }
        )
    return steps


async def _fallback_steps_from_run_logs(db: AsyncSession, run_id: int) -> list[dict]:
    """从 run_logs 加载步骤（AI/客户端执行路径不写 report.json 时的回退口径）。"""
    steps: list[dict] = []
    try:
        from sqlalchemy import select as _sl
        from app.db_models import RunLog

        r = await db.execute(_sl(RunLog).where(RunLog.run_id == run_id).order_by(RunLog.id))
        steps = _steps_from_run_log_rows(r.scalars().all())
    except Exception:
        logger.warning("无法从 run_logs 加载步骤: run=%d", run_id, exc_info=True)
    return steps


async def _get_batch_for_user(batch_id: int, user, db: AsyncSession):
    batch = await crud.get_run_batch(db, batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and batch.project_id not in allowed_ids:
        raise HTTPException(status_code=404, detail="Batch not found")
    return batch


async def _broadcast_batch_control(batch_id: int, event_type: str, status: str) -> None:
    try:
        from app.websocket import log_manager
        await log_manager.send_message(batch_id, {
            "type": event_type,
            "timestamp": tz_now().isoformat(),
            "batch_id": batch_id,
            "status": status,
            "message": f"batch {status}",
        })
    except Exception:
        logger.debug("batch control WS broadcast failed", exc_info=True)


@router.post("/batches/{batch_id}/pause")
async def pause_batch(batch_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)) -> dict:
    """暂停正在运行的批次（当前步骤结束后在检查点停下）。"""
    from app import execution_control

    batch = await _get_batch_for_user(batch_id, user, db)
    if batch.status != "running":
        raise HTTPException(status_code=409, detail=f"仅 running 状态可暂停，当前为 {batch.status}")
    ok = await execution_control.request_pause(batch_id)
    if not ok:
        raise HTTPException(status_code=409, detail="批次已停止，无法暂停")
    try:
        from app.services.control_store import request_pause as _db_pause
        await _db_pause(db, batch_id)
    except Exception:  # noqa: BLE001
        logger.warning("写入批次暂停标记失败 batch=%s", batch_id, exc_info=True)
    batch.status = "paused"
    await db.commit()
    await _broadcast_batch_control(batch_id, "batch_paused", "paused")
    return {"id": batch_id, "status": "paused", "message": "已请求暂停"}


@router.post("/batches/{batch_id}/resume")
async def resume_batch(batch_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)) -> dict:
    """继续已暂停的批次。"""
    from app import execution_control

    batch = await _get_batch_for_user(batch_id, user, db)
    if batch.status != "paused":
        raise HTTPException(status_code=409, detail=f"仅 paused 状态可继续，当前为 {batch.status}")
    ok = await execution_control.request_resume(batch_id)
    if not ok:
        raise HTTPException(status_code=409, detail="批次已停止，无法继续")
    try:
        from app.services.control_store import clear_pause as _db_resume
        await _db_resume(db, batch_id)
    except Exception:  # noqa: BLE001
        logger.warning("清除批次暂停标记失败 batch=%s", batch_id, exc_info=True)
    batch.status = "running"
    await db.commit()
    await _broadcast_batch_control(batch_id, "batch_resumed", "running")
    return {"id": batch_id, "status": "running", "message": "已继续执行"}


@router.post("/batches/{batch_id}/stop")
async def stop_batch(batch_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)) -> dict:
    """停止批次：后续用例不再执行，剩余 pending 标为 cancelled。"""
    from app import execution_control

    batch = await _get_batch_for_user(batch_id, user, db)
    if batch.status not in ("running", "paused"):
        raise HTTPException(status_code=409, detail=f"仅 running/paused 可停止，当前为 {batch.status}")
    await execution_control.request_stop(batch_id)
    try:
        from app.services.control_store import request_stop as _db_request_stop
        await _db_request_stop(db, batch_id)
    except Exception:  # noqa: BLE001 - 跨进程标记失败不应阻塞本 worker 停止
        logger.warning("写入批次停止标记失败 batch=%s", batch_id, exc_info=True)
    # 038 US3：在途 run 也标记为 cancelled（执行循环会在下一检查点退出）
    n = await crud.cancel_remaining_batch_runs(
        db, batch_id, message="用户停止执行", include_running=True,
    )
    batch.status = "cancelled"
    batch.finished_at = tz_now()
    await db.commit()
    await _broadcast_batch_control(batch_id, "batch_cancelled", "cancelled")
    return {
        "id": batch_id,
        "status": "cancelled",
        "cancelled_runs": n,
        "message": "已请求停止",
    }


@router.put("/batches/{batch_id}")
async def update_batch(batch_id: int, body: BatchUpdate, admin=Depends(require_admin), db: AsyncSession = Depends(get_async_db)) -> dict:
    """更新批次名称"""
    batch = await crud.update_run_batch(db, batch_id, name=body.name)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    return {
        "id": batch.id,
        "name": batch.name,
        "status": batch.status,
        "total_cases": batch.total_cases,
        "passed": batch.passed,
        "failed": batch.failed,
    }


@router.get("/batches/{batch_id}/export")
async def export_batch(
    batch_id: int,
    format: str = "html",
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """导出批次报告：``format=html``（默认，离线HTML）/ ``format=junit``（JUnit XML，033 US2）。"""
    try:
        detail = await ReportService.export_batch_report(db, batch_id, user)
    except BatchNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))

    if str(format).lower() == "junit":
        from app.services.junit_report import build_junit_xml

        # 导出服务仅从 report.json 取步骤（UI/客户端执行路径无该文件）——
        # JUnit 场景补 run_logs 回退，保证失败步骤可被映射为 <error>
        runs = detail.get("runs") or []
        for run_info in runs:
            if not run_info.get("steps"):
                run_info["steps"] = await _fallback_steps_from_run_logs(db, run_info.get("run_id"))
        xml = await asyncio.to_thread(build_junit_xml, detail, runs)
        return Response(
            content=xml,
            media_type="application/xml",
            headers={
                "Content-Disposition": f'attachment; filename="voyantest-batch-{batch_id}.xml"',
            },
        )

    runs = detail.get("runs") or []
    for run_info in runs:
        if not run_info.get("steps"):
            run_info["steps"] = await _fallback_steps_from_run_logs(db, run_info.get("run_id"))
    html = await asyncio.to_thread(render_batch_report_html, detail)
    filename = f"batch_{batch_id}_{tz_now().strftime('%Y%m%d_%H%M%S')}.html"
    # RFC 5987 文件名，兼容中文批次名场景
    safe_ascii = filename.encode("ascii", "ignore").decode("ascii") or f"batch_{batch_id}.html"
    return HTMLResponse(
        content=html,
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_ascii}"',
        },
    )


@router.delete("/batches/{batch_id}")
async def delete_batch(batch_id: int, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)) -> dict:
    """删除运行批次及其关联数据"""
    batch = await crud.get_run_batch(db, batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and batch.project_id not in allowed_ids:
        raise HTTPException(status_code=403, detail="无权操作该批次")
    try:
        success = await crud.delete_run_batch(db, batch_id)
        if not success:
            raise HTTPException(status_code=404, detail="Batch not found")
        return {"message": "Batch deleted"}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Delete batch %s failed", batch_id)
        raise HTTPException(status_code=500, detail=f"Failed to delete batch: {e}")


@router.post("/compare")
async def compare_batches(
    batch_a: int,
    batch_b: int,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """对比两个批次的运行结果。"""
    from app.crud.run import get_run_batch

    a = await get_run_batch(db, batch_a)
    b = await get_run_batch(db, batch_b)
    if not a or not b:
        raise HTTPException(status_code=404, detail="Batch not found")
    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and (a.project_id not in allowed_ids or b.project_id not in allowed_ids):
        raise HTTPException(status_code=404, detail="Batch not found")

    return {
        "a": {"id": a.id, "name": a.name, "status": a.status, "passed": a.passed, "failed": a.failed, "total": a.total_cases},
        "b": {"id": b.id, "name": b.name, "status": b.status, "passed": b.passed, "failed": b.failed, "total": b.total_cases},
        "passed_diff": (b.passed or 0) - (a.passed or 0),
        "failed_diff": (b.failed or 0) - (a.failed or 0),
    }


@router.post("/batches/{batch_id}/rerun-failed")
async def rerun_failed_batch(
    batch_id: int,
    kinds: str | None = None,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """031（US5）+ 049：用失败用例创建新批次（parent_batch_id 关联）。

    - ``kinds`` 可选，逗号分隔的失败类别（如 ``env``），仅重跑这些类别；
    - 实现下沉到 ``app.services.batch_rerun``，自动重试复用同一条链路。
    """
    batch = await _get_batch_for_user(batch_id, user, db)
    if batch is None:
        raise HTTPException(status_code=404, detail="批次不存在")

    if str(batch.status or "") in ("running", "pending"):
        raise HTTPException(status_code=409, detail="批次仍在运行，请等结束后再重跑失败用例")

    kind_set = {k.strip() for k in str(kinds or "").split(",") if k.strip()} or None

    from app.services.batch_rerun import create_rerun_batch

    result = await create_rerun_batch(
        db,
        batch,
        kinds=kind_set,
        triggered_by=getattr(user, "username", None),
        user_id=getattr(user, "id", None),
    )
    if result["batch"] is None:
        detail = (
            "该批次没有指定类别的失败用例" if kind_set
            else "该批次没有失败用例，无需重跑"
        )
        raise HTTPException(status_code=409, detail=detail)

    payload = {
        "batch_id": result["batch"].id,
        "total": result["total"],
        "parent_batch_id": batch_id,
        "status": "running",
    }
    if kind_set:
        payload["kinds"] = sorted(kind_set)
    return payload
