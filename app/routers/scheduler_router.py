from __future__ import annotations

import logging
from fastapi import APIRouter, HTTPException, Depends
from typing import List
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import SQLAlchemyError
from .. import crud, models
from app.auth import require_admin, get_current_user, get_user_project_filter
from app.database import get_async_db
from datetime import datetime
from app.tz import now as tz_now
from croniter import croniter

logger = logging.getLogger(__name__)


ALLOWED_TASK_TYPES = ("testcase", "module", "project", "api_case", "api_scenario", "api_import")


async def _validate_target(db: AsyncSession, task_type: str, target_id: int) -> int:
    """031（US8）：创建/更新定时任务前校验类型与目标存在性。

    此前未知类型与不存在的 target 会被静默接受，直到执行时才失败（日志里只有一句
    「定时任务用例不存在」）—— 现改为创建即 400/404 可读报错。返回目标项目 ID（project 类型即自身）。
    """
    ttype = str(task_type or "").strip()
    if ttype not in ALLOWED_TASK_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的 task_type: {ttype!r}（可选 {'/'.join(ALLOWED_TASK_TYPES)}）",
        )
    if ttype == "project":
        project = await crud.get_project(db, int(target_id))
        if project is None:
            raise HTTPException(status_code=404, detail=f"目标项目不存在: {target_id}")
        return int(target_id)
    project_id = await _resolve_task_project_id(db, ttype, int(target_id))
    if project_id is None:
        raise HTTPException(status_code=404, detail=f"目标不存在（{ttype}:{target_id}）")
    return int(project_id)


async def _sync_scheduler(row) -> None:
    """把数据库中的任务同步到正在运行的调度器。停用或删除则从内存移除。"""
    from app.scheduler import scheduler

    if row is None:
        return
    try:
        if getattr(row, "enabled", False):
            await scheduler.add_task(
                str(row.id),
                row.name,
                row.cron_expression,
                row.task_type,
                int(row.target_id),
                enabled=True,
                description=row.description or "",
                # 033（US6）：正式环境字段
                environment_id=getattr(row, "environment_id", None),
            )
        else:
            await scheduler.remove_task(str(row.id))
    except Exception:
        logger.exception("同步定时任务到调度器失败 id=%s", getattr(row, "id", "?"))


async def _resolve_task_project_id(db: AsyncSession, task_type: str, target_id: int) -> int | None:
    """根据任务类型解析目标的所属项目 ID。"""
    if task_type == "project":
        return target_id
    if task_type == "module":
        module = await crud.get_module(db, target_id)
        return module.project_id if module else None
    if task_type == "testcase":
        case = await crud.get_test_case(db, target_id)
        return case.project_id if case else None
    if task_type == "api_case":
        # 031（US8）：定时单条接口用例（含 UI 用例，执行器按 case_kind 分发）
        case = await crud.get_test_case(db, target_id)
        return case.project_id if case else None
    if task_type == "api_scenario":
        from app.crud import api_scenario as crud_scenario

        scenario = await crud_scenario.get_scenario(db, target_id)
        return scenario.project_id if scenario else None
    if task_type == "api_import":
        from app import db_models

        row = await db.get(db_models.ApiImport, target_id)
        return row.project_id if row else None
    return None


router = APIRouter(
    prefix="/api",
    tags=["定时任务"],
)


@router.get("/schedules", response_model=List[models.Schedule])
async def list_schedules(
    admin=Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
) -> list[models.Schedule]:
    """获取所有定时任务"""
    return await crud.list_scheduled_tasks(db)


@router.post("/schedules", response_model=models.Schedule)
async def create_schedule(
    schedule: models.ScheduleCreate,
    user=Depends(get_current_user),
    admin=Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
) -> models.Schedule:
    """创建定时任务"""
    try:
        # 031（US8）：先校验类型与目标存在性，再做项目权限检查
        target_project_id = await _validate_target(db, schedule.task_type, schedule.target_id)
        allowed_ids = get_user_project_filter(user)
        if allowed_ids is not None and target_project_id not in allowed_ids:
            raise HTTPException(status_code=403, detail="无权为该目标创建定时任务")

        if not croniter.is_valid(schedule.cron_expression):
            raise HTTPException(status_code=400, detail="Invalid cron expression")

        itr = croniter(schedule.cron_expression, tz_now())
        next_run = itr.get_next(datetime)

        created = await crud.create_scheduled_task(
            db,
            name=schedule.name,
            cron_expression=schedule.cron_expression,
            task_type=schedule.task_type,
            target_id=schedule.target_id,
            enabled=schedule.enabled,
            description=schedule.description or "",
            next_run_at=next_run,
            environment_id=schedule.environment_id,
        )
        await _sync_scheduler(created)
        return created
    except HTTPException:
        raise
    except (ValueError, SQLAlchemyError):
        # ValueError: croniter.CroniterBadCronError；SQLAlchemyError: 数据库写入失败
        logger.exception("创建定时任务失败")
        raise HTTPException(status_code=400, detail="Could not create schedule")


@router.put("/schedules/{schedule_id}", response_model=models.Schedule)
async def update_schedule(
    schedule_id: int,
    schedule: models.ScheduleUpdate,
    admin=Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
) -> models.Schedule:
    """更新定时任务"""
    # 先检查存在性
    if await crud.get_scheduled_task(db, schedule_id) is None:
        raise HTTPException(status_code=404, detail="Schedule not found")

    try:
        update_data = schedule.model_dump(exclude_unset=True)
        next_run_at = None
        if "cron_expression" in update_data:
            if not croniter.is_valid(update_data["cron_expression"]):
                raise HTTPException(status_code=400, detail="Invalid cron expression")
            itr = croniter(update_data["cron_expression"], tz_now())
            next_run_at = itr.get_next(datetime)

        result = await crud.update_scheduled_task(
            db,
            schedule_id,
            name=update_data.get("name"),
            cron_expression=update_data.get("cron_expression"),
            task_type=update_data.get("task_type"),
            target_id=update_data.get("target_id"),
            enabled=update_data.get("enabled"),
            description=update_data.get("description"),
            next_run_at=next_run_at,
            environment_id=update_data.get("environment_id"),
        )
        if result is None:
            raise HTTPException(status_code=404, detail="Schedule not found")
        await _sync_scheduler(result)
        return result
    except HTTPException:
        raise
    except (ValueError, SQLAlchemyError):
        # ValueError: croniter.CroniterBadCronError；SQLAlchemyError: 数据库写入失败
        logger.exception("更新定时任务失败 (id=%d)", schedule_id)
        raise HTTPException(status_code=400, detail="Could not update schedule")


@router.delete("/schedules/{schedule_id}")
async def delete_schedule(
    schedule_id: int,
    admin=Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """删除定时任务"""
    try:
        success = await crud.delete_scheduled_task(db, schedule_id)
        if not success:
            raise HTTPException(status_code=404, detail="Schedule not found")
        from app.scheduler import scheduler
        await scheduler.remove_task(str(schedule_id))
        return {"detail": "Schedule deleted"}
    except HTTPException:
        raise
    except (ValueError, SQLAlchemyError):
        # ValueError: CRUD 包装的错误；SQLAlchemyError: 数据库写入失败
        logger.exception("删除定时任务失败 (id=%d)", schedule_id)
        raise HTTPException(status_code=400, detail="Could not delete schedule")


@router.put("/schedules/{schedule_id}/toggle", response_model=models.Schedule)
async def toggle_schedule(
    schedule_id: int,
    admin=Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
) -> models.Schedule:
    """启用/禁用定时任务"""
    try:
        # 先读出当前 cron 表达式以便重新计算 next_run_at
        current = await crud.get_scheduled_task(db, schedule_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Schedule not found")

        next_run_at = None
        # 即将切换为启用时需要重新计算 next_run_at
        if not current.enabled:
            itr = croniter(current.cron_expression, tz_now())
            next_run_at = itr.get_next(datetime)

        result = await crud.toggle_scheduled_task(db, schedule_id, next_run_at=next_run_at)
        if result is None:
            raise HTTPException(status_code=404, detail="Schedule not found")
        await _sync_scheduler(result)
        return result
    except HTTPException:
        raise
    except (ValueError, SQLAlchemyError):
        # ValueError: croniter.CroniterBadCronError；SQLAlchemyError: 数据库写入失败
        logger.exception("切换定时任务状态失败 (id=%d)", schedule_id)
        raise HTTPException(status_code=400, detail="Could not toggle schedule")


@router.post("/schedules/{schedule_id}/run")
async def run_schedule_now(
    schedule_id: int,
    admin=Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """立即执行一次定时任务，不等待 cron。"""
    row = await crud.get_scheduled_task(db, schedule_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    from app.scheduler import ScheduledTask, scheduler

    if scheduler._executor is None:
        raise HTTPException(status_code=503, detail="调度器尚未就绪")
    task = ScheduledTask(
        id=str(row.id),
        name=row.name,
        cron_expression=row.cron_expression,
        task_type=row.task_type,
        target_id=int(row.target_id),
        enabled=True,
        description=row.description or "",
    )
    result = await scheduler._executor(task)
    return result or {}
