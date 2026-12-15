"""并发执行辅助（051）。

只负责「按并发度跑一批可独立执行的任务，并按原顺序收集结果」，
不关心用例类型；浏览器/API 的具体执行留在调用方。

设计约束：
- 每个任务自带 DB session（调用方传入的 runner 内部自取），本模块不持有会话；
- 结果按输入下标回填，保证报告顺序与请求一致；
- 任一任务异常不影响其他任务，异常向上返回 None 由调用方补记录。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Sequence

logger = logging.getLogger(__name__)


async def run_parallel_ordered(
    items: Sequence[Any],
    fn: Callable[[Any], Awaitable[Any]],
    *,
    concurrency: int,
    abort_event: asyncio.Event | None = None,
) -> list[Any]:
    """按并发度执行 ``fn(item)``，返回与 ``items`` 等长的有序结果。

    ``abort_event`` 置位后尚未开始的任务直接跳过（结果为 None），
    正在执行的任务不被打断——与批次「停止」语义保持一致。
    """
    results: list[Any] = [None] * len(items)
    sem = asyncio.Semaphore(max(1, int(concurrency)))

    async def _one(idx: int, item: Any) -> None:
        if abort_event is not None and abort_event.is_set():
            return
        async with sem:
            if abort_event is not None and abort_event.is_set():
                return
            try:
                results[idx] = await fn(item)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - 单任务失败不能拖垮整批
                logger.exception("并行任务失败 idx=%s", idx)
                results[idx] = None

    await asyncio.gather(*(_one(i, item) for i, item in enumerate(items)))
    return results


async def run_api_batch_parallel(
    precreated_runs: Sequence[tuple],
    *,
    batch_id: int,
    concurrency: int,
    environment_id: int | None,
    api_spec_patch: dict | None,
    shared_client,
    session_reuse: bool,
    stop_on_error: bool = False,
    project_id: int | None = None,
    project_limit: int | None = None,
    extra_variables: dict | None = None,
    url_rewrites: list[dict] | None = None,
) -> list[dict]:
    """纯 API 批次的并发执行（051 Phase 1）。

    ``precreated_runs`` 为 ``(case_id, run_id, is_init, group, row)`` 五元组，
    与串行路径共用同一套预创建记录；每例独立 session，写库由
    ``run_api_case_server -> save_run_results`` 自开 session 完成。
    """
    from sqlalchemy import update as sa_update

    from app import db_models, execution_control
    from app.database import AsyncSessionLocal
    from app.crud import run as crud_run
    from core.runner._api_execution import run_api_case_server
    from core.runner._persistence import mark_run_failed
    from core.runner._governor import get_api_governor

    try:
        from app.config import get_settings

        _settings = get_settings()
    except Exception:  # noqa: BLE001 - 测试/脚本环境允许无配置
        _settings = None
    _global_limit = int(getattr(_settings, "global_api_concurrency", 16) or 16)
    _default_project_limit = int(getattr(_settings, "project_api_concurrency", 8) or 8)
    if project_limit is None and project_id is not None:
        try:
            from sqlalchemy import select as sa_select

            from app.models.project import Project

            async with AsyncSessionLocal() as _db:
                project_limit = (
                    await _db.execute(
                        sa_select(Project.max_concurrency).where(Project.id == int(project_id))
                    )
                ).scalar_one_or_none()
        except Exception:  # noqa: BLE001 - 读取失败时用全局默认
            project_limit = None
    governor = get_api_governor(_global_limit, _default_project_limit)

    abort = asyncio.Event()
    conc = max(1, min(32, int(concurrency)))

    async def _mark_parallelism() -> None:
        async with AsyncSessionLocal() as db:
            await db.execute(
                sa_update(db_models.RunBatch)
                .where(db_models.RunBatch.id == batch_id)
                .values(parallelism=conc)
            )
            _run_ids = [int(r[1]) for r in precreated_runs if r[1] is not None]
            if _run_ids:
                await db.execute(
                    sa_update(db_models.TestRun)
                    .where(db_models.TestRun.id.in_(_run_ids))
                    .values(worker_label="server:0")
                )
            await db.commit()

    try:
        await _mark_parallelism()
    except Exception:  # noqa: BLE001 - 观测字段失败不阻断执行
        logger.warning("写入并行标记失败 batch=%s", batch_id, exc_info=True)

    async def _run_one(entry: tuple) -> dict | None:
        from app.services.control_store import wait_if_paused_or_stopped

        case_id, run_id, _is_init, _group, _row = entry
        if abort.is_set():
            return None
        if await wait_if_paused_or_stopped(batch_id):
            return None
        try:
            async with governor.slot(project_id or 0, project_limit):
                async with AsyncSessionLocal() as case_db:
                    result = await run_api_case_server(
                        case_id,
                        db=case_db,
                        batch_id=batch_id,
                        run_id=run_id,
                        environment_id=environment_id,
                        spec_patch=api_spec_patch,
                        client=shared_client,
                        session_reuse=session_reuse,
                        release_db_during_run=True,
                        case_variables=extra_variables,
                        url_rewrites=url_rewrites,
                    )
        except Exception as exc:  # noqa: BLE001 - 单例异常必须落到预创建 run
            logger.exception("API 并发用例失败 case=%s batch=%s", case_id, batch_id)
            try:
                async with AsyncSessionLocal() as fail_db:
                    await mark_run_failed(
                        fail_db, run_id, f"API 并发执行异常: {exc}", batch_id=batch_id
                    )
                    await fail_db.commit()
            except Exception:  # noqa: BLE001
                logger.warning("标记并发失败记录失败 run=%s", run_id, exc_info=True)
            result = {
                "case_id": case_id,
                "status": "failed",
                "error": str(exc),
                "batch_id": batch_id,
            }
        if stop_on_error and isinstance(result, dict) and result.get("status") == "failed":
            abort.set()
        return result

    results = await run_parallel_ordered(
        list(precreated_runs), _run_one, concurrency=conc, abort_event=abort
    )

    # 停止：未开始及剩余 pending 统一取消；stop_on_error：未开始的标记失败
    from app.services.control_store import is_stopped_any

    stopped = await is_stopped_any(batch_id)
    try:
        async with AsyncSessionLocal() as final_db:
            if stopped:
                await crud_run.cancel_remaining_batch_runs(
                    final_db, batch_id, message="用户停止执行"
                )
            elif abort.is_set():
                for _entry, result in zip(precreated_runs, results):
                    if result is not None:
                        continue
                    _cid, _rid = _entry[0], _entry[1]
                    await mark_run_failed(
                        final_db, _rid, "因前序用例失败而停止（stop_on_error）",
                        batch_id=batch_id,
                    )
            await final_db.commit()
    except Exception:  # noqa: BLE001
        logger.warning("并发批次收尾失败 batch=%s", batch_id, exc_info=True)

    # 未执行的任务补一个结果占位（调用方通常只关心计数）
    filled: list[dict] = []
    for entry, result in zip(precreated_runs, results):
        if result is None:
            filled.append({
                "case_id": entry[0],
                "status": "cancelled",
                "error": "已停止，用例未执行",
                "batch_id": batch_id,
            })
        else:
            filled.append(result)
    return filled


async def run_ui_batch_parallel(
    precreated_runs: Sequence[tuple],
    *,
    batch_id: int,
    workers: int,
    managers: Sequence[Any],
    execute: Callable[[tuple, Any, Any], Awaitable[dict | None]],
    mark_failed: Callable[..., Awaitable[Any]],
    stop_on_error: bool = False,
    delay_ms: int = 0,
) -> list[dict]:
    """UI 批次多 worker 并发执行（051 Phase 4）。

    ``managers`` 为每个 worker 的浏览器管理器（独立实例，避免串行）；
    ``execute(entry, db, manager)`` 由调用方实现（通常是
    ``run_test_case_via_agent`` 的包装），``mark_failed(db, run_id, msg, batch_id=...)``
    用于失败/异常兜底落库。每条用例使用独立 DB session，避免 AsyncSession
    并发使用；浏览器按 slot 串行复用（同一 worker 内不并发）。
    """
    import time as _time

    from sqlalchemy import update as sa_update

    from app import db_models, execution_control
    from app.database import AsyncSessionLocal
    from app.crud import run as crud_run

    items = list(precreated_runs)
    conc = max(1, min(8, int(workers), len(items) or 1))
    abort = asyncio.Event()
    results: list[dict | None] = [None] * len(items)
    slots: asyncio.Queue[int] = asyncio.Queue()
    for _i in range(conc):
        slots.put_nowait(_i)
    start_lock = asyncio.Lock()
    last_start = [0.0]

    try:
        async with AsyncSessionLocal() as db:
            await db.execute(
                sa_update(db_models.RunBatch)
                .where(db_models.RunBatch.id == batch_id)
                .values(parallelism=conc)
            )
            await db.commit()
    except Exception:  # noqa: BLE001 - 观测字段失败不阻断执行
        logger.warning("写入 UI 并行标记失败 batch=%s", batch_id, exc_info=True)

    async def _one(idx: int, entry: tuple) -> None:
        from app.services.control_store import wait_if_paused_or_stopped

        case_id, run_id = entry[0], entry[1]
        slot = await slots.get()
        try:
            if abort.is_set():
                return
            if await wait_if_paused_or_stopped(batch_id):
                return
            if delay_ms and idx > 0:
                async with start_lock:
                    wait = last_start[0] + max(0, int(delay_ms)) / 1000.0 - _time.monotonic()
                    if wait > 0:
                        await asyncio.sleep(wait)
                    last_start[0] = _time.monotonic()
            try:
                async with AsyncSessionLocal() as mark_db:
                    await mark_db.execute(
                        sa_update(db_models.TestRun)
                        .where(db_models.TestRun.id == run_id)
                        .values(worker_label=f"server:{slot}")
                    )
                    await mark_db.commit()
            except Exception:  # noqa: BLE001
                logger.debug("写入 worker_label 失败 run=%s", run_id, exc_info=True)

            async with AsyncSessionLocal() as case_db:
                result = await execute(entry, case_db, managers[slot])
                if result is None:
                    fail_msg = "OTA AgentRunner 不可用（执行中返回 None）"
                    await mark_failed(case_db, run_id, fail_msg, batch_id=batch_id)
                    await case_db.commit()
                    result = {
                        "case_id": case_id, "status": "failed",
                        "error": fail_msg, "batch_id": batch_id,
                    }
            results[idx] = result
            if stop_on_error and isinstance(result, dict) and result.get("status") == "failed":
                abort.set()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 单例异常必须落到预创建 run
            logger.exception("UI 并发用例失败 case=%s batch=%s", case_id, batch_id)
            try:
                async with AsyncSessionLocal() as fail_db:
                    await mark_failed(
                        fail_db, run_id, f"UI 并发执行异常: {exc}", batch_id=batch_id
                    )
                    await fail_db.commit()
            except Exception:  # noqa: BLE001
                logger.warning("标记 UI 并发失败记录失败 run=%s", run_id, exc_info=True)
            results[idx] = {
                "case_id": case_id, "status": "failed",
                "error": str(exc), "batch_id": batch_id,
            }
            if stop_on_error:
                abort.set()
        finally:
            slots.put_nowait(slot)

    await asyncio.gather(*(_one(i, e) for i, e in enumerate(items)))

    from app.services.control_store import is_stopped_any

    stopped = await is_stopped_any(batch_id)
    try:
        async with AsyncSessionLocal() as final_db:
            if stopped:
                await crud_run.cancel_remaining_batch_runs(
                    final_db, batch_id, message="用户停止执行"
                )
            elif abort.is_set():
                for entry, result in zip(items, results):
                    if result is not None:
                        continue
                    await mark_failed(
                        final_db, entry[1], "因前序用例失败而停止（stop_on_error）",
                        batch_id=batch_id,
                    )
            await final_db.commit()
    except Exception:  # noqa: BLE001
        logger.warning("UI 并发批次收尾失败 batch=%s", batch_id, exc_info=True)

    filled: list[dict] = []
    for entry, result in zip(items, results):
        if result is None:
            filled.append({
                "case_id": entry[0], "status": "cancelled",
                "error": "已停止，用例未执行", "batch_id": batch_id,
            })
        else:
            filled.append(result)
    return filled
