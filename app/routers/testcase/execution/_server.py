"""服务端执行端点 — OTA（AgentRunner）在服务端跑浏览器。

- POST /api/testcases/{case_id}/run         — 单用例
- POST /api/testcases/{case_id}/run-debug   — 调试模式（带暂停+WS广播）
- POST /api/testcases/batch-run             — 批量
- POST /api/testcases/module/{module_id}/run   — 模块下所有用例
- POST /api/testcases/project/{project_id}/run — 项目下所有用例

注意: run_test_case / run_batch_test_cases 在函数体内延迟
从 app.routers.testcase.execution 包导入，以便测试 monkeypatch(execution, "run_test_case", ...)
能生效 — 直接 import core.runner 会绕过包级 monkeypatch。
"""
from __future__ import annotations

import asyncio as _asyncio
import logging
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.auth import get_current_user, get_user_project_filter
from app.database import get_async_db
from app.tz import now as tz_now
from app.services.notifications import notify_batch_completed

from ._schemas import BatchRunRequest, DebugRunRequest

logger = logging.getLogger(__name__)

router = APIRouter()

# 模块级集合：防止调试后台 Task 被 GC（endpoint 局部 set 会在返回后失效）
_DEBUG_TASKS: set = set()
_BG_TASKS: set = set()


def _spawn(coro) -> None:
    """脱离当前 HTTP 请求的取消域。长任务放在请求的 background task 里，
    结束时会和 MCP 的 anyio 取消域冲突，下一次复用浏览器会卡住。"""
    task = _asyncio.create_task(coro)
    _BG_TASKS.add(task)

    def _on_done(t) -> None:
        _BG_TASKS.discard(t)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:  # 后台异常必须留下日志，否则批次会静默卡住
            logger.error("后台执行任务失败", exc_info=(type(exc), exc, exc.__traceback__))

    task.add_done_callback(_on_done)


async def _ensure_environment_project(db: AsyncSession, environment_id: int | None, project_id: int) -> None:
    """093 安全修复：执行入口拒绝跨项目 environment_id（防读取他人环境变量/secret）。"""
    if not environment_id:
        return
    from app.crud.environment import get_environment_for_project

    env = await get_environment_for_project(db, environment_id, project_id)
    if env is None:
        raise HTTPException(status_code=404, detail="环境不存在或不属于当前项目")


@router.post("/{case_id}/run")
async def run_test_case_endpoint(
    case_id: int,
    background_tasks: BackgroundTasks,
    user=Depends(get_current_user),
    environment_id: Optional[int] = None,
    backend: Optional[str] = None,
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """运行单个测试用例 - 创建单用例批次

    Query ``backend``: 仅 ``ota``（历史名称会规范化为 ota）。
    """
    db_case = await crud.get_test_case(db, case_id)
    if db_case is None:
        raise HTTPException(status_code=404, detail="Test case not found")

    if backend is not None:
        from app.runtime_config import normalize_execution_backend
        backend = normalize_execution_backend(backend)
    else:
        backend = "ota"

    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and db_case.project_id not in allowed_ids:
        raise HTTPException(status_code=404, detail="Test case not found")

    await _ensure_environment_project(db, environment_id, db_case.project_id)

    batch = await crud.create_run_batch(db, project_id=db_case.project_id, total_cases=1, triggered_by=getattr(user, 'username', None))

    user_id = getattr(user, "id", None)
    batch_id = batch.id

    from app.routers.testcase import execution as _exec

    async def _run_and_notify() -> None:
        try:
            await _exec.run_test_case(
                case_id, batch_id, environment_id=environment_id, backend=backend,
                owner_id=user_id,
            )
        finally:
            if user_id:
                await notify_batch_completed(batch_id, user_id)

    _spawn(_run_and_notify())

    return {
        "id": batch_id,
        "status": "running",
        "batch_id": batch_id,
        "backend": backend,
    }


@router.post("/{case_id}/run-debug")
async def run_test_case_debug(
    case_id: int,
    req: DebugRunRequest = DebugRunRequest(),
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """启动调试运行——打开 WebSocket 桥接和暂停模式。"""
    db_case = await crud.get_test_case(db, case_id)
    if db_case is None:
        raise HTTPException(status_code=404, detail="Test case not found")

    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and db_case.project_id not in allowed_ids:
        raise HTTPException(status_code=404, detail="Test case not found")

    await _ensure_environment_project(db, req.environment_id, db_case.project_id)

    batch = await crud.create_run_batch(db, project_id=db_case.project_id, total_cases=1, triggered_by=getattr(user, 'username', None))

    run = await crud.create_test_run(
        db, case_id, "running",
        start_time=tz_now(),
        end_time=tz_now(),
        duration=0,
        batch_id=batch.id,
    )

    await db.commit()

    async def _run_debug():
        try:
            await _run_debug_mode(case_id, batch.id, run.id, req.environment_id)
        finally:
            _DEBUG_TASKS.discard(task)

    task = _asyncio.create_task(_run_debug())
    _DEBUG_TASKS.add(task)
    task.add_done_callback(_DEBUG_TASKS.discard)

    return {
        "batch_id": batch.id,
        "run_id": run.id,
        "case_id": case_id,
        "status": "debug_running",
        "message": "调试模式已启动，请通过 WebSocket 连接 /ws/logs/{} 接收实时事件".format(run.id),
    }


async def _run_debug_mode(case_id: int, batch_id: int, run_id: int, environment_id: Optional[int] = None):
    """在后台运行调试模式，通过 run_id 建立 WS 桥接。"""
    from app.routers.testcase import execution as _exec

    try:
        _ = await _exec.run_test_case(
            case_id=case_id,
            batch_id=batch_id,
            environment_id=environment_id,
            debug_mode=True,
            run_id=run_id,
        )
        from app.websocket import LogBroadcaster
        await LogBroadcaster.remove_pause_event(run_id)
    except Exception as exc:
        logger.exception("Debug run failed")
        # 093：调试异常也要把预创建 TestRun/Batch 收敛为 failed，避免永久 running
        try:
            from app.database import AsyncSessionLocal
            from core.runner._persistence import mark_run_failed

            async with AsyncSessionLocal() as _dbg_db:
                await mark_run_failed(
                    _dbg_db, run_id, f"调试执行异常: {exc}", batch_id=batch_id,
                )
        except Exception:  # noqa: BLE001 - 状态收敛失败不影响错误广播
            logger.warning("调试失败状态收敛失败 run_id=%s", run_id, exc_info=True)
        try:
            from app.websocket import LogBroadcaster
            await LogBroadcaster.log_run_complete(run_id, status="error", error=str(exc))
        except Exception:
            pass


@router.post("/batch-run")
async def batch_run_cases(req: BatchRunRequest, background_tasks: BackgroundTasks, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)) -> dict:
    """批量运行选中的测试用例 - 创建批次"""
    if not req.case_ids:
        raise HTTPException(status_code=400, detail="No cases selected")

    # 2026-09-30 修复：批量指定客户端 → 走客户端派发（与 /batch-run-client 同一实现）。
    # 前端「批量执行 + 选客户端」此前因 BatchRunRequest 缺字段被静默忽略、实际跑在服务端。
    if getattr(req, "data_pool_id", None):
        if req.agent_name or req.shard_agents or req.agent_names or req.shard_count is not None:
            raise HTTPException(status_code=400, detail="数据池暂只支持服务端执行，请勿同时指定客户端/分片")

    if req.agent_name or req.shard_agents or req.agent_names or req.shard_count is not None:
        from app.routers.testcase.execution._client import batch_run_client
        from app.routers.testcase.execution._schemas import BatchCaseIdsRequest

        return await batch_run_client(
            BatchCaseIdsRequest(
                case_ids=req.case_ids,
                agent_name=req.agent_name,
                init_case_ids=req.init_case_ids or [],
                environment_id=req.environment_id,
                init_policy=req.init_policy or "before_each",
                shard_agents=req.shard_agents,
                agent_names=req.agent_names,
                shard_count=req.shard_count,
                network_profile=req.network_profile,
            ),
            user=user,
            db=db,
        )

    async def _load_test_cases(cids: list[int]) -> list:
        result = []
        for cid in cids:
            tc = await crud.get_test_case(db, cid)
            if tc:
                result.append(tc)
        return result

    test_cases = await _load_test_cases(req.case_ids)

    if not test_cases:
        raise HTTPException(status_code=404, detail="No valid test cases found")

    allowed_ids = get_user_project_filter(user)
    # 093 安全修复：逐条校验所有用例的项目归属（原实现只看首例，可混入他人项目用例越权执行）
    projects = {c.project_id for c in test_cases}
    if allowed_ids is not None and any(p not in allowed_ids for p in projects):
        raise HTTPException(status_code=404, detail="No valid test cases found")
    if len(projects) != 1:
        raise HTTPException(status_code=400, detail="批量执行仅支持同一项目的用例")
    project_id = test_cases[0].project_id

    case_ids = [c.id for c in test_cases]
    init_case_ids = req.init_case_ids or []
    init_policy = req.init_policy or "before_each"
    if init_case_ids:
        init_cases = await _load_test_cases(list(init_case_ids))
        if len(init_cases) != len(set(init_case_ids)):
            raise HTTPException(status_code=400, detail="初始化用例不存在或不可用")
        if any(c.project_id != project_id for c in init_cases):
            raise HTTPException(status_code=400, detail="初始化用例必须与待执行用例属于同一项目")

    await _ensure_environment_project(db, req.environment_id, project_id)

    # 069：测试数据池（项目/环境隔离校验），值作为运行时变量注入 API 用例
    url_rewrites: list[dict] | None = None
    try:
        from app.services.virtual_services import resolve_rewrites as _resolve_rewrites

        url_rewrites = await _resolve_rewrites(db, project_id=project_id, environment_id=req.environment_id) or None
    except Exception:  # noqa: BLE001 - 虚拟服务不可用不应影响执行
        url_rewrites = None

    extra_variables: dict | None = None
    if getattr(req, "data_pool_id", None):
        from app.services import data_pools as _data_pools

        extra_variables = await _data_pools.validate_for_run(
            db,
            pool_id=req.data_pool_id,
            project_id=project_id,
            environment_id=req.environment_id,
        )

    if init_case_ids:
        init_tcs = await _load_test_cases(init_case_ids)
        for tc in init_tcs:
            if tc.project_id != project_id:
                raise HTTPException(status_code=400, detail=f"Init case {tc.id} is not in the same project")

    from core.runner._persistence import (
        build_batch_execution_queue,
        build_dataset_execution_queue,
    )

    # 039：数据集预检/展开（必须在创建批次之前）
    from app.services.dataset_execution import plan_batch_datasets, load_environment_values

    _env_values, _env_errors = await load_environment_values(
        db, getattr(req, "environment_id", None), project_id=project_id
    )
    if _env_errors:
        raise HTTPException(
            status_code=400,
            detail="环境变量读取失败：" + "、".join(_env_errors[:5]),
        )
    _plan_cases = list(test_cases) + (list(init_tcs) if init_case_ids else [])
    dataset_plan = await plan_batch_datasets(
        db,
        _plan_cases,
        dataset_id=getattr(req, "dataset_id", None),
        dataset_mode=getattr(req, "dataset_mode", None),
        loop_count=getattr(req, "loop_count", None),
        dataset_fail_fast=getattr(req, "dataset_fail_fast", None),
        env_values=_env_values,
    )
    if not dataset_plan.ok:
        raise HTTPException(status_code=400, detail="；".join(dataset_plan.errors[:5]))
    dataset_rows = {
        cid: rows for cid, rows in dataset_plan.rows_by_case.items() if rows
    }
    if dataset_rows:
        total = len(
            build_dataset_execution_queue(
                case_ids, init_case_ids, init_policy, dataset_rows
            )
        )
    else:
        total = len(build_batch_execution_queue(case_ids, init_case_ids, init_policy))

    # 033（US10）：用例间隔与首个失败即停止——**必须先于批次创建校验**，
    # 否则 400 会留下 running 但 0 run 的孤儿批次（2026-10-09 页面实测发现）
    from app.config import get_settings as _get_settings_batch
    from app.routers.testcase.execution._schemas import validate_delay_ms

    try:
        delay_ms = validate_delay_ms(req.delay_ms, _get_settings_batch().api_batch_delay_max_ms)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    stop_on_error = bool(req.stop_on_error)

    # 051：并发度校验（纯 API 批次；UI 批次忽略）
    concurrency = req.concurrency
    if concurrency is not None:
        if (
            isinstance(concurrency, bool)
            or not isinstance(concurrency, int)
            or not 1 <= concurrency <= 32
        ):
            raise HTTPException(status_code=422, detail="concurrency 必须在 1–32")

    ui_workers = getattr(req, "ui_workers", None)
    if ui_workers is not None:
        if (
            isinstance(ui_workers, bool)
            or not isinstance(ui_workers, int)
            or not 1 <= ui_workers <= 8
        ):
            raise HTTPException(status_code=422, detail="ui_workers 必须在 1–8")

    # 074：网络档位校验/归一化（仅 UI 用例生效；API/混合批次忽略）
    network_profile = None
    if getattr(req, "network_profile", None) is not None:
        from core.network_profile import normalize_profile

        try:
            network_profile = normalize_profile(req.network_profile.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # 076：浏览器与移动设备仿真（仅 UI 用例生效）
    browser_override = getattr(req, "browser", None)
    if browser_override:
        browser_override = str(browser_override).strip().lower()
        if browser_override not in ("chromium", "firefox", "webkit"):
            raise HTTPException(status_code=422, detail="browser 必须是 chromium/firefox/webkit")
    device_profile = None
    if getattr(req, "device_profile", None) is not None:
        from core.device_emulation import normalize_profile as _normalize_device

        try:
            device_profile = _normalize_device(req.device_profile.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # 075：登录态池（storage_state）解析
    storage_state = None
    storage_state_id = getattr(req, "storage_state_id", None)
    if storage_state_id is not None:
        from app.models.storage_state import StorageState

        _ss = await db.get(StorageState, int(storage_state_id))
        if _ss is None or int(_ss.project_id) != int(project_id):
            raise HTTPException(status_code=404, detail="登录态不存在或不属于当前项目")
        storage_state = _ss.data

    # 062：准入控制，超限快速 429
    from app.services.admission import ensure_batch_admission
    await ensure_batch_admission(db, case_ids, project_id=project_id)

    batch = await crud.create_run_batch(
        db, project_id=project_id, total_cases=total,
        triggered_by=getattr(user, 'username', None),
        source=req.source, source_id=req.source_id,
    )
    from app.routers.testcase import execution as _exec
    batch_id = batch.id
    # 074：批次级网络档位落库（报告可回显）
    if network_profile:
        batch.network_profile = network_profile
        await db.commit()
    if storage_state_id is not None:
        batch.storage_state_id = int(storage_state_id)
        await db.commit()
    if browser_override:
        batch.browser = browser_override
        await db.commit()
    if device_profile:
        batch.device_profile = device_profile
        await db.commit()
    if dataset_plan.total_groups:
        batch.dataset_total = dataset_plan.total_groups
        await db.commit()
        from app.auth import log_audit

        await log_audit(
            db,
            getattr(user, "id", None),
            "batch.dataset_override",
            details={
                "batch_id": batch_id,
                "case_ids": case_ids,
                "dataset_id": getattr(req, "dataset_id", None),
                "mode": getattr(req, "dataset_mode", None),
                "loop_count": getattr(req, "loop_count", None),
                "dataset_fail_fast": getattr(req, "dataset_fail_fast", None),
                "groups": dataset_plan.total_groups,
            },
        )
    user_id = getattr(user, "id", None)

    # 031（US9）：接口用例的数据驱动执行参数（执行侧覆盖用例绑定）
    api_spec_patch = {
        "dataset_mode": req.dataset_mode,
        "loop_count": req.loop_count,
        "fail_policy": ("fail_fast" if req.fail_fast else "continue") if req.fail_fast is not None else None,
    }
    api_spec_patch = {k: v for k, v in api_spec_patch.items() if v is not None} or None

    async def _batch_and_notify() -> None:
        try:
            await _exec.run_batch_test_cases(
                case_ids,
                project_id,
                batch_id=batch_id,
                environment_id=req.environment_id,
                init_case_ids=init_case_ids,
                init_policy=init_policy,
                api_spec_patch=api_spec_patch,
                # 031（US10）：批次内复用会话（共享 httpx client）
                session_reuse=bool(req.session_reuse),
                # 033（US10）：运行器选项
                delay_ms=delay_ms,
                stop_on_error=stop_on_error,
                # 039：数据集覆盖（不写回用例）
                dataset_id=getattr(req, "dataset_id", None),
                dataset_mode=getattr(req, "dataset_mode", None),
                loop_count=getattr(req, "loop_count", None),
                dataset_fail_fast=getattr(req, "dataset_fail_fast", None),
                # 051：纯 API 批次并发度 / UI worker 数
                api_concurrency=concurrency,
                ui_workers=ui_workers,
                owner_id=user_id,
                extra_variables=extra_variables,
                url_rewrites=url_rewrites,
                network_profile=network_profile,
                storage_state=storage_state,
                browser_override=browser_override,
                device_profile=device_profile,
            )
        finally:
            if user_id:
                await notify_batch_completed(batch_id, user_id)

    from app.config import get_settings as _get_queue_settings

    _queue_enabled = bool(getattr(_get_queue_settings(), "queue_enabled", False))
    if (
        _queue_enabled
        and not dataset_plan.total_groups
        and not init_case_ids
        and not stop_on_error
        and not delay_ms
    ):
        from app.services import job_queue

        await job_queue.enqueue(
            db,
            "batch",
            {
                "batch_id": batch_id,
                "project_id": project_id,
                "case_ids": case_ids,
                "environment_id": req.environment_id,
                "concurrency": concurrency,
                "ui_workers": ui_workers,
                "triggered_by": getattr(user, "username", None),
                "user_id": getattr(user, "id", None),
                "extra_variables": extra_variables,
                "url_rewrites": url_rewrites,
                "network_profile": network_profile,
                "storage_state_id": storage_state_id,
                "browser": browser_override,
                "device_profile": device_profile,
            },
        )
        return {"batch_id": batch_id, "total": total, "started": total, "status": "queued"}

    _spawn(_batch_and_notify())

    return {"batch_id": batch_id, "total": total, "started": total, "status": "running"}


@router.post("/module/{module_id}/run")
async def run_module_test_cases(
    module_id: int,
    background_tasks: BackgroundTasks,
    user=Depends(get_current_user),
    environment_id: Optional[int] = None,
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """运行模块下所有测试用例 - 创建批次"""
    db_module = await crud.get_module(db, module_id)
    if db_module is None:
        raise HTTPException(status_code=404, detail="Module not found")

    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and db_module.project_id not in allowed_ids:
        raise HTTPException(status_code=404, detail="Module not found")

    test_cases = await crud.get_all_test_cases_for_module(db, module_id)
    if not test_cases:
        return {"message": f"No test cases found for module {module_id} to run."}

    case_ids = [c.id for c in test_cases]
    project_id = db_module.project_id
    await _ensure_environment_project(db, environment_id, project_id)

    batch = await crud.create_run_batch(
        db, project_id=project_id, total_cases=len(case_ids),
        triggered_by=getattr(user, 'username', None), source="full", source_id=module_id,
    )

    from app.routers.testcase import execution as _exec

    async def _run_module_batch() -> None:
        try:
            await _exec.run_batch_test_cases(
                case_ids,
                project_id,
                batch_id=batch.id,
                environment_id=environment_id,
                owner_id=getattr(user, 'id', None),
            )
        finally:
            # 093：模块整批执行补齐收尾（失败分类/重试/自愈/轮次/通知）
            if getattr(user, "id", None):
                await notify_batch_completed(batch.id, user.id)

    _spawn(_run_module_batch())

    return {"batch_id": batch.id, "total": len(test_cases), "started": len(test_cases), "status": "running"}


@router.post("/project/{project_id}/run")
async def run_project_test_cases(
    project_id: int,
    background_tasks: BackgroundTasks,
    user=Depends(get_current_user),
    environment_id: Optional[int] = None,
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """运行项目下所有测试用例 - 创建批次"""
    db_project = await crud.get_project(db, project_id)
    if db_project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    # 031（US8）：CI 令牌带项目范围时禁止跨项目触发（session 请求无范围，天然放行）
    from app.auth import enforce_current_token_project

    enforce_current_token_project(project_id)
    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and project_id not in allowed_ids:
        raise HTTPException(status_code=404, detail="Project not found")

    test_cases = await crud.get_all_test_cases_for_project(db, project_id)
    if not test_cases:
        return {"message": f"No test cases found for project {project_id} to run."}

    case_ids = [c.id for c in test_cases]

    await _ensure_environment_project(db, environment_id, project_id)

    batch = await crud.create_run_batch(
        db, project_id=project_id, total_cases=len(case_ids),
        triggered_by=getattr(user, 'username', None), source="full", source_id=project_id,
    )

    from app.routers.testcase import execution as _exec

    async def _run_project_batch() -> None:
        try:
            await _exec.run_batch_test_cases(
                case_ids,
                project_id,
                batch_id=batch.id,
                environment_id=environment_id,
                owner_id=getattr(user, 'id', None),
            )
        finally:
            if getattr(user, "id", None):
                await notify_batch_completed(batch.id, user.id)

    _spawn(_run_project_batch())

    return {"batch_id": batch.id, "total": len(test_cases), "started": len(test_cases), "status": "running"}
