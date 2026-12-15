# core/runner/_persistence.py
"""测试运行结果持久化到数据库。

本模块职责：
    1. 公开 API：save_run_results（创建/更新单条 TestRun + 关联日志 + 批次计数）
    2. DB 辅助：mark_run_running / mark_run_failed / update_run_on_completion
       / precreate_pending_runs / append_run_logs
       — 把 _execution.py 和 _orchestrator.py 中重复的 SQL 收敛到一处

SessionLocal 使用说明
---------------------
save_run_results 是公共 API 入口，调用方不一定持有 db session（例如
从 HTTP handler 收到结果后直接落库），因此这里保留 `AsyncSessionLocal()`
自管理生命周期。其他辅助函数（mark_*/precreate_*/update_*/append_*）都
接收外部传入的 db session，由调用方负责 commit / rollback / close，
避免重复打开连接。
"""
import asyncio
import logging
from datetime import datetime
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud, database as db_mod

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 公开 API — 独立 session 生命周期（HTTP handler 友好）
# ---------------------------------------------------------------------------


def effective_run_status(existing: str | None, incoming: str) -> str:
    """038 US3：已取消的 run 不被后续终态覆盖。"""
    if existing == "cancelled" and incoming != "cancelled":
        return "cancelled"
    return incoming


async def _apply_failure_triage(db_run, status: str, report_path, logs) -> None:
    """049：为失败运行写入分类与原因；非失败保持为空。

    报告 JSON 可能较大，解析放在线程池里，避免拖慢批次落库的事件循环。
    """
    if str(status or "") != "failed":
        db_run.failure_kind = None
        db_run.failure_reason = None
        return
    try:
        from app.services.failure_triage import classify_run

        triaged = await asyncio.to_thread(
            classify_run, status="failed", report_path=report_path, logs=logs
        )
    except Exception:  # noqa: BLE001 - 分类失败不应影响执行结果落库
        logger.warning("失败分类计算失败，按 unknown 记录", exc_info=True)
        triaged = ("unknown", "")
    if triaged:
        db_run.failure_kind, db_run.failure_reason = triaged


async def save_run_results(
    case_id: int | None,
    status: str,
    start_time: datetime,
    end_time: datetime,
    duration: float,
    report_path: Optional[str],
    log_path: Optional[str],
    logs: list[dict],
    batch_id: Optional[int] = None,
    run_id: Optional[int] = None,
    is_init: bool = False,
    display_name: Optional[str] = None,
    dataset_group: Optional[int] = None,
    dataset_row: Optional[dict] = None,
) -> int | None:
    async with db_mod.AsyncSessionLocal() as db:
        try:
            from app import db_models

            if run_id:
                result = await db.execute(
                    select(db_models.TestRun).where(db_models.TestRun.id == run_id)
                )
                db_run = result.scalar_one_or_none()
                if db_run:
                    # 038 US3：已被停止的 run 不得被后续终态覆盖
                    status = effective_run_status(db_run.status, status)
                    db_run.status = status
                    db_run.start_time = start_time
                    db_run.end_time = end_time
                    db_run.duration = duration
                    db_run.report_path = report_path
                    db_run.log_path = log_path
                    await _apply_failure_triage(db_run, status, report_path, logs)
                else:
                    run_id = None

            # 复用同批次下预创建的 pending/running 行，避免 OTA/批量路径重复建 run。
            # case_id 为空的场景步骤不能按 NULL 匹配，否则会串到别的自定义步骤。
            if not run_id and batch_id and case_id is not None:
                _conditions = [
                    db_models.TestRun.batch_id == batch_id,
                    db_models.TestRun.case_id == case_id,
                    db_models.TestRun.status.in_(("pending", "running")),
                ]
                if dataset_group is not None:
                    _conditions.append(db_models.TestRun.dataset_group == dataset_group)
                result = await db.execute(
                    select(db_models.TestRun).where(*_conditions).limit(1)
                )
                db_run = result.scalar_one_or_none()
                if db_run:
                    run_id = db_run.id
                    db_run.status = status
                    db_run.start_time = start_time
                    db_run.end_time = end_time
                    db_run.duration = duration
                    db_run.report_path = report_path
                    db_run.log_path = log_path
                    if dataset_group is not None:
                        db_run.dataset_group = dataset_group
                    if dataset_row is not None:
                        db_run.dataset_row = dataset_row
                    await _apply_failure_triage(db_run, status, report_path, logs)

            if not run_id:
                db_run = db_models.TestRun(
                    case_id=case_id,
                    batch_id=batch_id,
                    status=status,
                    start_time=start_time,
                    end_time=end_time,
                    duration=duration,
                    report_path=report_path,
                    log_path=log_path,
                    is_init=is_init,
                    display_name=display_name,
                    dataset_group=dataset_group,
                    dataset_row=dataset_row,
                )
                await _apply_failure_triage(db_run, status, report_path, logs)
                db.add(db_run)
                await db.commit()
                await db.refresh(db_run)

            for log_entry in logs:
                db_log = db_models.RunLog(
                    run_id=db_run.id,
                    step_id=log_entry.get('step_id'),
                    level=log_entry['level'],
                    message=log_entry['message'],
                    screenshot_path=log_entry.get('screenshot_path'),
                )
                db.add(db_log)
            await db.commit()
            logger.info("Test run results saved, run ID = %s, batch_id = %s", db_run.id, batch_id)

            # 054：有视觉基线时做一次最终页面截图对比；失败不影响执行结果
            try:
                from app.services.visual_regression import maybe_compare_run
                vd = await maybe_compare_run(db, db_run)
                if vd:
                    db_run.visual_diff = vd
                    await db.commit()
            except Exception:
                logger.debug("视觉回归对比跳过 run=%s", db_run.id, exc_info=True)

            if batch_id:
                await crud.update_batch_counters(db, batch_id, status)
                await db.commit()
            return db_run.id
        except SQLAlchemyError:
            await db.rollback()
            logger.exception("Failed to save run results")
            return None


# ---------------------------------------------------------------------------
# DB 辅助函数 — 接受外部 session，统一收敛重复 SQL
# ---------------------------------------------------------------------------


async def mark_run_running(db: AsyncSession, run_id: int) -> bool:
    """将预创建的 pending TestRun 状态更新为 running。

    Returns True 当至少一行被更新；False 表示 run_id 不存在。
    """
    from app import db_models

    stmt = (
        update(db_models.TestRun)
        .where(db_models.TestRun.id == run_id)
        .values(status="running")
    )
    r = await db.execute(stmt)
    await db.commit()
    return r.rowcount > 0


async def mark_run_failed(
    db: AsyncSession,
    run_id: int,
    message: str,
    batch_id: int | None = None,
    start_time: Optional[datetime] = None,
    end_time: Optional[datetime] = None,
) -> None:
    """将 TestRun 标记为 failed 并追加一条 CRITICAL 日志。

    如果提供了 batch_id，还会调用 ``crud.update_batch_counters`` 更新
    批次计数。异常会 rollback 并记录日志，不向调用方抛出。
    会话若被先前的 flush 失败污染（PendingRollbackError），回滚后重试一次。
    """
    from app import db_models
    from app.tz import now as tz_now

    try:
        from app.services.failure_triage import classify_failure

        _kind, _reason = classify_failure(error_text=str(message or ""))
    except Exception:  # noqa: BLE001 - 分类失败不阻塞失败状态写入
        logger.warning("mark_run_failed 分类失败", exc_info=True)
        _kind, _reason = "unknown", None

    async def _apply() -> None:
        _now = end_time or tz_now()
        _start = start_time or _now
        stmt = (
            update(db_models.TestRun)
            # 执行链审计：已终态的运行（如用户停止时标记的 cancelled）不得被
            # 并发完成的异常/收尾路径覆盖，也不应重复累加批次计数。
            .where(
                db_models.TestRun.id == run_id,
                db_models.TestRun.status.in_(("pending", "running")),
            )
            .values(
                status="failed",
                start_time=_start,
                end_time=_now,
                duration=(_now - _start).total_seconds() if _start and _now else 0.0,
                failure_kind=_kind,
                failure_reason=_reason,
            )
        )
        result = await db.execute(stmt)
        if int(getattr(result, "rowcount", 0) or 0) == 0:
            await db.rollback()
            return
        _log = db_models.RunLog(
            run_id=run_id, step_id=None, level="CRITICAL",
            message=message, screenshot_path=None,
        )
        db.add(_log)
        await db.commit()
        if batch_id:
            try:
                await crud.update_batch_counters(db, batch_id, "failed")
                await db.commit()
            except SQLAlchemyError:
                logger.exception("Failed to update batch counters")
                await db.rollback()

    try:
        await _apply()
    except SQLAlchemyError:
        logger.exception("Failed to mark run %s as failed", run_id)
        try:
            await db.rollback()
            await _apply()  # 回滚恢复会话后重试一次（污染会话场景）
        except Exception:  # noqa: BLE001 - 重试仍失败时不再抛错
            logger.debug("retry mark_run_failed failed run=%s", run_id, exc_info=True)
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001 - rollback 自身已失败，避免再次抛错
                pass


async def mark_run_skipped(
    db: AsyncSession,
    run_id: int,
    message: str,
    batch_id: int | None = None,
) -> None:
    """039：将 TestRun 标记为 skipped（前序数据组失败等），并追加日志。"""
    from app import db_models
    from app.tz import now as tz_now

    async def _apply() -> None:
        _now = tz_now()
        stmt = (
            update(db_models.TestRun)
            # 执行链审计：仅未终态的运行可被标记 skipped；已停止/已完成的运行
            # 不能被覆盖，也不应重复触发计数。
            .where(
                db_models.TestRun.id == run_id,
                db_models.TestRun.status.in_(("pending", "running")),
            )
            .values(status="skipped", start_time=_now, end_time=_now, duration=0.0)
        )
        result = await db.execute(stmt)
        if int(getattr(result, "rowcount", 0) or 0) == 0:
            await db.rollback()
            return
        db.add(
            db_models.RunLog(
                run_id=run_id, step_id=None, level="WARNING",
                message=message, screenshot_path=None,
            )
        )
        await db.commit()
        # 执行链审计：skipped 也属于完成态，必须触发批次状态重算/收尾，
        # 否则 fail_fast 跳过剩余数据组的批次会永远停在 running。
        if batch_id:
            try:
                await crud.update_batch_counters(db, batch_id, "skipped")
                await db.commit()
            except SQLAlchemyError:
                logger.exception("Failed to update batch counters for skipped run %s", run_id)
                await db.rollback()

    try:
        await _apply()
    except SQLAlchemyError:
        logger.exception("Failed to mark run %s as skipped", run_id)
        try:
            await db.rollback()
            await _apply()
        except Exception:  # noqa: BLE001 - 重试仍失败时不再抛错
            logger.debug("retry mark_run_skipped failed run=%s", run_id, exc_info=True)
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001
                pass


async def update_run_on_completion(
    db: AsyncSession,
    run_id: int,
    status: str,
    start_time: datetime,
    end_time: datetime,
    duration: float,
    report_path: Optional[str],
    run_log_entries: list[dict],
    batch_id: Optional[int] = None,
) -> None:
    """用例完成时统一更新 TestRun + 追加 RunLog + 更新批次计数。

    失败会 rollback 但不抛出 — 调用方通常已经在异常路径上。
    """
    from app import db_models

    try:
        stmt = (
            update(db_models.TestRun)
            .where(db_models.TestRun.id == run_id)
            .values(
                status=status,
                start_time=start_time,
                end_time=end_time,
                duration=duration,
                report_path=report_path,
                log_path=None,
            )
        )
        await db.execute(stmt)
        await append_run_logs(db, run_id, run_log_entries)
        await db.commit()
        if batch_id:
            try:
                await crud.update_batch_counters(db, batch_id, status)
                await db.commit()
            except SQLAlchemyError:
                logger.exception("Failed to update batch counters")
                await db.rollback()
    except SQLAlchemyError:
        logger.exception("Failed to update TestRun %s", run_id)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001 - rollback 自身已失败，避免再次抛错
            pass


async def append_run_logs(db: AsyncSession, run_id: int, log_entries: list[dict]) -> None:
    """批量追加 RunLog。失败时 rollback，但不抛出（供非关键路径调用）。"""
    from app import db_models

    try:
        for log_entry in log_entries:
            db_log = db_models.RunLog(
                run_id=run_id,
                step_id=log_entry.get('step_id'),
                level=log_entry['level'],
                message=log_entry['message'],
                screenshot_path=log_entry.get('screenshot_path'),
            )
            db.add(db_log)
        await db.commit()
    except SQLAlchemyError:
        logger.exception("Failed to append run logs for run %s", run_id)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001 - rollback 自身已失败，避免再次抛错
            pass


def build_batch_execution_queue(
    case_ids: list[int],
    init_case_ids: list[int] | None = None,
    init_policy: str = "once",
) -> list[tuple[int, bool]]:
    """按 init_policy 展开执行队列：``[(case_id, is_init), ...]``。

    - ``once``：init… 然后 main…
    - ``before_each``：每个 main 前重复跑全部 init
    """
    inits = list(init_case_ids or [])
    mains = list(case_ids or [])
    queue: list[tuple[int, bool]] = []
    if init_policy == "before_each" and inits:
        for main_id in mains:
            for init_id in inits:
                queue.append((init_id, True))
            queue.append((main_id, False))
    else:
        for init_id in inits:
            queue.append((init_id, True))
        for main_id in mains:
            queue.append((main_id, False))
    return queue


async def precreate_pending_runs(
    db: AsyncSession,
    case_ids: list[int],
    batch_id: int,
    init_case_ids: list[int] | None = None,
    init_policy: str = "once",
) -> list[tuple[int, int, bool]]:
    """在浏览器启动之前预创建 pending TestRun 记录。

    Returns ``[(case_id, run_id, is_init), ...]`` 按执行顺序。
    ``before_each`` 下同一 init 可对应多条 TestRun。
    失败会 rollback 并返回已创建的部分列表（best-effort）。
    """
    from app import db_models

    queue = build_batch_execution_queue(case_ids, init_case_ids, init_policy)
    precreated: list[tuple[int, int, bool]] = []
    try:
        for cid, is_init in queue:
            from app.services.worker_registry import WORKER_ID

            pending_run = db_models.TestRun(
                case_id=cid, batch_id=batch_id, status="pending",
                start_time=None, end_time=None, is_init=is_init,
                owner_worker_id=WORKER_ID,
            )
            db.add(pending_run)
            await db.flush()
            precreated.append((cid, pending_run.id, is_init))
        await db.commit()
    except SQLAlchemyError:
        logger.exception("Failed to pre-create TestRun records")
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001 - rollback 自身已失败，避免再次抛错
            pass
    return precreated


def build_dataset_execution_queue(
    case_ids: list[int],
    init_case_ids: list[int] | None = None,
    init_policy: str = "once",
    dataset_rows: dict[int, list[dict]] | None = None,
    dataset_group_numbers: dict[int, list[int]] | None = None,
) -> list[tuple[int, bool, int | None, dict | None]]:
    """039：按数据组展开执行队列。

    ``dataset_rows``: case_id -> 该用例展开后的数据行列表（每组一行）。
    返回 ``[(case_id, is_init, dataset_group, dataset_row), ...]``；
    未绑定数据集的用例保持单组（group=None, row=None）。
    """
    inits = list(init_case_ids or [])
    mains = list(case_ids or [])
    rows_map = dataset_rows or {}

    def _items(cid: int, is_init: bool):
        rows = rows_map.get(cid)
        if not rows:
            yield (cid, is_init, None, None)
            return
        _numbers = (dataset_group_numbers or {}).get(cid)
        for index, row in enumerate(rows, start=1):
            group = int(_numbers[index - 1]) if _numbers and index - 1 < len(_numbers) else index
            yield (cid, is_init, group, row)

    queue: list[tuple[int, bool, int | None, dict | None]] = []
    if init_policy == "before_each" and inits:
        for main_id in mains:
            for init_id in inits:
                queue.extend(_items(init_id, True))
            queue.extend(_items(main_id, False))
    else:
        for init_id in inits:
            queue.extend(_items(init_id, True))
        for main_id in mains:
            queue.extend(_items(main_id, False))
    return queue


async def precreate_dataset_runs(
    db: AsyncSession,
    case_ids: list[int],
    batch_id: int,
    init_case_ids: list[int] | None = None,
    init_policy: str = "once",
    dataset_rows: dict[int, list[dict]] | None = None,
    dataset_group_numbers: dict[int, list[int]] | None = None,
) -> list[tuple[int, int, bool, int | None, dict | None]]:
    """039：预创建带数据组身份的 pending TestRun。

    Returns ``[(case_id, run_id, is_init, dataset_group, dataset_row), ...]``。
    失败会 rollback 并返回已创建的部分列表（best-effort）。
    """
    from app import db_models

    queue = build_dataset_execution_queue(
        case_ids, init_case_ids, init_policy, dataset_rows, dataset_group_numbers
    )
    precreated: list[tuple[int, int, bool, int | None, dict | None]] = []
    try:
        for cid, is_init, group, row in queue:
            pending_run = db_models.TestRun(
                case_id=cid, batch_id=batch_id, status="pending",
                start_time=None, end_time=None, is_init=is_init,
                dataset_group=group, dataset_row=row,
            )
            db.add(pending_run)
            await db.flush()
            precreated.append((cid, pending_run.id, is_init, group, row))
        await db.commit()
    except SQLAlchemyError:
        logger.exception("Failed to pre-create dataset TestRun records")
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001 - rollback 自身已失败，避免再次抛错
            pass
    return precreated
