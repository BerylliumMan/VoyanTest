"""客户端 Agent 执行端点 — 浏览器跑在远端 Agent 上（仅 OTA / AgentBridge）。

- POST /api/testcases/{case_id}/run-client    — 单用例推到 Agent
- POST /api/testcases/batch-run-client       — 批量推到 Agent

每个端点都会:
1. 校验活跃 execution AgentDefinition（须启用工具）
2. 选可用 Agent（本 worker WS 或 DB 心跳跨 worker）
3. 走 AgentBridge / create_pending_agent_run（poller 接管）
"""
from __future__ import annotations

import asyncio as _asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud, db_models
from app.crud import agent_definition as crud_agent_definition
from app.auth import get_current_user, get_user_project_filter
from app import database as db_mod
from app.database import get_async_db

from ._schemas import BatchCaseIdsRequest
import inspect  # noqa: E402  兼容同步打桩

logger = logging.getLogger(__name__)

_OTA_AGENT_REQUIRED = (
    "OTA 执行需要启用工具的活跃 execution AgentDefinition，"
    "请先在设置中配置并启用至少一个工具"
)

router = APIRouter()


def _normalize_shard_targets(body) -> list[str]:
    """051 Phase 3：校验分片参数，返回客户端名列表（空表示不分片）。"""
    names = list(getattr(body, "shard_agents", None) or getattr(body, "agent_names", None) or [])
    count = getattr(body, "shard_count", None)
    if count is not None:
        if not names:
            raise HTTPException(status_code=422, detail="shard_count 需配合 shard_agents 使用")
        if not 2 <= count <= 8:
            raise HTTPException(status_code=422, detail="shard_count 必须在 2–8")
        if len(names) != count:
            raise HTTPException(status_code=422, detail="shard_count 与 shard_agents 数量不一致")
    if not names:
        return []
    if not 2 <= len(names) <= 8:
        raise HTTPException(status_code=422, detail="分片客户端数量必须在 2–8")
    if len(set(names)) != len(names):
        raise HTTPException(status_code=422, detail="分片客户端不能重复")
    if getattr(body, "init_case_ids", None):
        raise HTTPException(status_code=400, detail="分片执行暂不支持初始化用例")
    return names


def _split_shards(
    items: list, names: list[str], durations: dict[int, float] | None = None,
) -> list[tuple[str, list]]:
    """切分用例到分片。

    默认保持连续切块（块大小最多相差 1）；给定历史耗时时用 LPT：
    长用例优先分配到当前负载最小的分片，片内仍按原顺序执行。
    """
    total = len(items)
    n = max(1, len(names))
    if durations and total:
        loads = [0.0] * n
        buckets: list[list[tuple[int, object]]] = [[] for _ in range(n)]
        order = sorted(
            range(total),
            key=lambda i: float(durations.get(int(items[i].get("id") or 0), 0.0)),
            reverse=True,
        )
        for idx in order:
            target = min(range(n), key=lambda k: loads[k])
            buckets[target].append((idx, items[idx]))
            loads[target] += float(durations.get(int(items[idx].get("id") or 0), 0.0)) or 1.0
        chunks: list[tuple[str, list]] = []
        for name, bucket in zip(names, buckets):
            if not bucket:
                continue
            bucket.sort(key=lambda pair: pair[0])
            chunks.append((name, [item for _, item in bucket]))
        return chunks

    base, extra = divmod(total, n)
    chunks = []
    idx = 0
    for i, name in enumerate(names):
        size = base + (1 if i < extra else 0)
        chunk = items[idx:idx + size]
        idx += size
        if chunk:
            chunks.append((name, chunk))
    return chunks



async def _online_agents():
    """在线客户端列表。

    ``agent_manager.get_online_agents`` 的真实实现是 async，但部分测试用同步 lambda 打桩，
    这里统一兼容：返回值可等待就 await，否则直接使用。
    """
    from agent.manager import agent_manager  # 局部导入：与函数内其他用法保持一致

    agents = agent_manager.get_online_agents()
    if inspect.isawaitable(agents):
        agents = await agents
    return agents

async def _case_avg_durations(db: AsyncSession, case_ids: list[int]) -> dict[int, float]:
    """近 90 天已通过 run 的平均耗时（秒）；无历史返回空。"""
    if not case_ids:
        return {}
    try:
        from sqlalchemy import func, select

        from app.models.batch import TestRun
        from app.tz import now as _now

        cutoff = _now().timestamp() - 90 * 86400
        rows = (
            await db.execute(
                select(TestRun.case_id, func.avg(TestRun.duration))
                .where(
                    TestRun.case_id.in_(case_ids),
                    TestRun.status == "passed",
                    TestRun.start_time.is_not(None),
                    func.extract("epoch", TestRun.start_time) >= cutoff,
                )
                .group_by(TestRun.case_id)
            )
        ).all()
        return {int(cid): float(avg) for cid, avg in rows if cid is not None and avg is not None}
    except Exception:  # noqa: BLE001 - 优化失败退回连续切块
        return {}


async def _find_online_agent_in_db(db: AsyncSession, agent_name: str | None) -> dict | None:
    """跨 worker 兜底：查 DB 中最近 120s 内有心跳或 status=online 的 Agent。"""
    try:
        result = await db.execute(
            text("SELECT id, name FROM agents WHERE (last_heartbeat > NOW() - INTERVAL '120 seconds' OR (status='online' AND last_heartbeat IS NULL))"
                 + (" AND name=:name" if agent_name else "")),
            {"name": agent_name} if agent_name else {},
        )
        row = result.first()
        if row:
            return {"id": row[0], "name": row[1]}
    except Exception:
        pass
    return None


async def _create_pending_execution(
    db: AsyncSession,
    case_id: int,
    agent_name: str | None,
    agent_def,
    batch_id: int | None = None,
    user_id: int | None = None,
    environment_id: Optional[int] = None,
    is_init: bool = False,
    seq: int | None = None,
    reuse_browser_session: bool = False,
    dataset_group: int | None = None,
    dataset_row: dict | None = None,
) -> dict:
    """在 DB 中创建待执行 OTA 记录，由拥有 Agent WS 连接的 worker 轮询接管。"""
    from app.db_models import AgentRun

    agent_name_text = agent_name or "unknown"
    def_id = getattr(agent_def, "id", None) or 1

    goal = {"type": "client_exec", "case_id": case_id, "agent_name": agent_name_text}
    if batch_id:
        goal["batch_id"] = batch_id
    if user_id:
        goal["user_id"] = user_id
    if environment_id:
        goal["environment_id"] = environment_id
    if is_init:
        goal["is_init"] = True
    if seq is not None:
        goal["seq"] = int(seq)
    if reuse_browser_session:
        goal["reuse_browser_session"] = True
    if dataset_group is not None:
        goal["dataset_group"] = int(dataset_group)
    if dataset_row is not None:
        goal["dataset_row"] = dataset_row

    ar = AgentRun(
        agent_definition_id=def_id,
        case_id=case_id,
        goal=goal,
        status="pending",
    )
    db.add(ar)
    await db.commit()
    await db.refresh(ar)

    return {
        "id": ar.id,
        "case_id": case_id,
        "status": "queued",
        "agent_name": agent_name_text,
        "message": f"用例已排队，等待 {agent_name_text} 执行",
    }


async def _require_ota_agent_def(db: AsyncSession):
    """返回启用工具的活跃 execution AgentDefinition，否则 HTTP 400。"""
    from core.agent_ota import should_use_ota_agent

    active = await crud_agent_definition.get_active_by_type(db, "execution")
    if not should_use_ota_agent(active):
        raise HTTPException(status_code=400, detail=_OTA_AGENT_REQUIRED)
    return active


@router.post("/{case_id}/run-client")
async def run_test_case_on_client(
    case_id: int,
    user=Depends(get_current_user),
    agent_name: Optional[str] = None,
    environment_id: Optional[int] = None,
    backend: Optional[str] = None,
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """Run a test case on a connected client agent via OTA AgentBridge.

    Query ``backend``: 仅 ``ota``（历史名称会规范化为 ota）。
    """
    from agent.manager import agent_manager
    from app.runtime_config import normalize_execution_backend
    from core.agent_bridge import AgentBridge, create_pending_agent_run

    db_case = await crud.get_test_case(db, case_id)
    if db_case is None:
        raise HTTPException(status_code=404, detail="Test case not found")

    backend = normalize_execution_backend(backend)

    allowed_ids = get_user_project_filter(user)
    if allowed_ids is not None and db_case.project_id not in allowed_ids:
        raise HTTPException(status_code=404, detail="Test case not found")

    active_agent_def = await _require_ota_agent_def(db)

    agents = await _online_agents()
    if not agent_name:
        if agents:
            agent_name = agents[0].name
        else:
            db_agent = await _find_online_agent_in_db(db, None)
            if not db_agent:
                raise HTTPException(status_code=400, detail="No client agents available")
            agent_name = db_agent["name"]

    # 跨 worker：Agent 在 DB 在线 → pending，由持有 WS 的 worker poller 接管
    if await _find_online_agent_in_db(db, agent_name):
        arun = await create_pending_agent_run(
            db, active_agent_def, db_case.id, agent_name, environment_id,
            user_id=getattr(user, "id", None),
        )
        return {"message": f"Agent #{arun.id} queued via AI Agent", "agent_run_id": arun.id}

    # 本 worker：DB 心跳可能滞后，但本地有 WS
    if not agents:
        raise HTTPException(status_code=400, detail="No client agents available")
    matched = [a for a in agents if a.name == agent_name]
    if not matched:
        raise HTTPException(status_code=400, detail=f"Agent '{agent_name}' not found or offline")
    agent = matched[0]

    _sw_batch = await crud.create_run_batch(
        db, project_id=db_case.project_id, name=db_case.name or "",
        total_cases=1, triggered_by=getattr(user, "username", None),
    )
    bridge = AgentBridge(agent_manager, db, active_agent_def)
    arun = await bridge.orchestrate(
        case_id=db_case.id,
        agent_id=agent.name,
        goal={"type": "client_exec", "case_id": db_case.id, "agent_name": agent.name},
        environment_id=environment_id,
        existing_batch_id=_sw_batch.id,
        notify_user_id=getattr(user, "id", None),
    )
    return {
        "message": f"Agent #{arun.id} executing via AI Agent",
        "agent_run_id": arun.id,
        "backend": backend,
    }


@router.post("/batch-run-client")
async def batch_run_client(body: BatchCaseIdsRequest, user=Depends(get_current_user), db: AsyncSession = Depends(get_async_db)) -> dict:
    """Run multiple test cases sequentially on a connected client agent via OTA."""
    from agent.manager import agent_manager
    from app.runtime_config import normalize_execution_backend
    from core.agent_bridge import AgentBridge
    from core.runner._persistence import (
        build_batch_execution_queue,
        build_dataset_execution_queue,
        precreate_dataset_runs,
        precreate_pending_runs,
    )

    body.backend = normalize_execution_backend(body.backend)

    # 074：批次级网络档位（客户端执行同样下发）
    network_profile = None
    if getattr(body, "network_profile", None) is not None:
        from core.network_profile import normalize_profile

        try:
            network_profile = normalize_profile(body.network_profile.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # 051 Phase 3：分片参数先行校验（错误码与客户端在线状态无关）
    _shard_names = _normalize_shard_targets(body)

    active_agent_def = await _require_ota_agent_def(db)

    case_ids = body.case_ids
    init_case_ids = body.init_case_ids or []
    init_policy = getattr(body, "init_policy", None) or "before_each"
    if not case_ids:
        raise HTTPException(status_code=400, detail="No test case IDs provided")

    # 042：自动展开批次跳过已隔离用例
    _quarantined_skipped = 0
    try:
        from app.services.quality_flaky import filter_auto_cases
        case_ids, _quarantined_skipped = await filter_auto_cases(db, list(case_ids), getattr(body, "source", None))
        if _quarantined_skipped and not case_ids:
            raise HTTPException(status_code=400, detail="全部用例已隔离，已跳过")
    except HTTPException:
        raise
    except Exception:
        logger.warning("Flaky 隔离过滤失败，按原用例继续", exc_info=True)

    agents = await _online_agents()
    agent_name = body.agent_name
    requested_labels = {str(x).strip() for x in (getattr(body, "agent_labels", None) or []) if str(x).strip()}

    if requested_labels:
        matched_by_labels = [a for a in agents if requested_labels.issubset(set(getattr(a, "labels", None) or []))]
        if not matched_by_labels:
            raise HTTPException(
                status_code=409,
                detail=f"没有满足标签 {sorted(requested_labels)} 的在线客户端",
            )
        agents = matched_by_labels
        if not agent_name:
            idle = [a for a in agents if not agent_manager.is_busy(a.name)]
            agent_name = (idle or agents)[0].name
            body.agent_name = agent_name

    if agent_name:
        if agents:
            matched = [a for a in agents if a.name == agent_name]
            if matched:
                if requested_labels and not requested_labels.issubset(set(getattr(matched[0], "labels", None) or [])):
                    raise HTTPException(
                        status_code=409,
                        detail=f"客户端 '{agent_name}' 不满足标签 {sorted(requested_labels)}",
                    )
                agent = matched[0]
            else:
                if not await _find_online_agent_in_db(db, agent_name):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Agent '{agent_name}' not found or offline",
                    )
                agent = None  # 跨 worker
                agents = []
        else:
            if not await _find_online_agent_in_db(db, agent_name):
                raise HTTPException(status_code=400, detail="No client agents available")
            agent = None
    else:
        if agents:
            agent = agents[0]
            agent_name = agent.name
            body.agent_name = agent_name
        else:
            db_agent = await _find_online_agent_in_db(db, None)
            if not db_agent:
                raise HTTPException(status_code=400, detail="No client agents available")
            agent_name = db_agent["name"]
            body.agent_name = agent_name
            agent = None

    # 039：数据集预检/展开（在创建批次之前）
    from app.services.dataset_execution import plan_batch_datasets, load_environment_values

    _plan_cases = []
    for _cid in dict.fromkeys([*case_ids, *init_case_ids]):
        _tc = await crud.get_test_case(db, _cid)
        if _tc is not None:
            _plan_cases.append(_tc)
    # 093：环境变量按用例项目归属校验（混批在下方返回 400；单项目时禁止跨项目环境）
    _env_project = (
        _plan_cases[0].project_id
        if _plan_cases and len({int(t.project_id) for t in _plan_cases}) == 1
        else None
    )
    _env_values, _env_errors = await load_environment_values(
        db, getattr(body, "environment_id", None), project_id=_env_project
    )
    if _env_errors:
        raise HTTPException(
            status_code=400,
            detail="环境变量读取失败：" + "、".join(_env_errors[:5]),
        )
    dataset_plan = await plan_batch_datasets(
        db,
        _plan_cases,
        dataset_id=getattr(body, "dataset_id", None),
        dataset_mode=getattr(body, "dataset_mode", None),
        loop_count=getattr(body, "loop_count", None),
        dataset_fail_fast=getattr(body, "dataset_fail_fast", None),
        env_values=_env_values,
    )
    if not dataset_plan.ok:
        raise HTTPException(status_code=400, detail="；".join(dataset_plan.errors[:5]))
    dataset_rows = {
        cid: rows for cid, rows in dataset_plan.rows_by_case.items() if rows
    }

    if dataset_rows:
        exec_queue = build_dataset_execution_queue(
            list(case_ids), list(init_case_ids), init_policy, dataset_rows
        )
    else:
        exec_queue = [
            (cid, is_init, None, None)
            for cid, is_init in build_batch_execution_queue(
                list(case_ids), list(init_case_ids), init_policy
            )
        ]

    # 加载用例基本信息（权限 / 批次名）；步骤由 Bridge 自行加载
    case_infos: list[dict] = []
    missing_ids: list[int] = []
    for cid, is_init, group, row in exec_queue:
        tc = await crud.get_test_case(db, cid)
        if tc is None:
            missing_ids.append(int(cid))
            continue
        case_infos.append({
            "id": tc.id,
            "name": tc.name,
            "project_id": tc.project_id,
            "is_init": is_init,
            "dataset_group": group,
            "dataset_row": row,
        })
    if missing_ids:
        raise HTTPException(
            status_code=400, detail=f"用例不存在: {', '.join(str(i) for i in missing_ids[:10])}"
        )
    if not case_infos:
        raise HTTPException(status_code=400, detail="No valid test cases found")

    allowed_ids = get_user_project_filter(user)
    # 093 安全修复：逐条校验项目归属，且不允许跨项目混批
    _projects = {int(c["project_id"]) for c in case_infos if c.get("project_id") is not None}
    if allowed_ids is not None and any(p not in allowed_ids for p in _projects):
        raise HTTPException(status_code=404, detail="No valid test cases found")
    if len(_projects) != 1:
        raise HTTPException(status_code=400, detail="批量执行仅支持同一项目的用例")
    project_id = case_infos[0]["project_id"]
    # 093 安全修复：客户端执行入口同样拒绝跨项目 environment_id
    if getattr(body, "environment_id", None):
        from app.crud.environment import get_environment_for_project

        if await get_environment_for_project(db, body.environment_id, project_id) is None:
            raise HTTPException(status_code=404, detail="环境不存在或不属于当前项目")
    # 076：移动设备仿真
    device_profile = None
    if getattr(body, "device_profile", None) is not None:
        from core.device_emulation import normalize_profile as _normalize_device

        try:
            device_profile = _normalize_device(body.device_profile.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # 075：登录态池
    storage_state = None
    _ssid = getattr(body, "storage_state_id", None)
    if _ssid is not None:
        from app.models.storage_state import StorageState

        _ss = await db.get(StorageState, int(_ssid))
        if _ss is None or int(_ss.project_id) != int(project_id):
            raise HTTPException(status_code=404, detail="登录态不存在或不属于当前项目")
        storage_state = _ss.data
    if allowed_ids is not None and project_id not in allowed_ids:
        raise HTTPException(status_code=404, detail="No valid test cases found")

    # 051 Phase 3：多客户端分片派发（仅本 worker 在线客户端；初始化/数据集暂不支持）
    if _shard_names:
        online_names = {a.name for a in agents}
        _missing = [n for n in _shard_names if n not in online_names]
        if _missing:
            raise HTTPException(
                status_code=400,
                detail="分片客户端不在线或不在当前 worker：" + "、".join(_missing),
            )
        if dataset_rows:
            raise HTTPException(status_code=400, detail="分片执行暂不支持数据集")
        if init_case_ids:
            raise HTTPException(status_code=400, detail="分片执行暂不支持初始化用例")

        from app import execution_control as _ec_shard
        from app.db_models import TestRun as _TestRun
        from app.tz import now as _tz_now_shard
        from core.runner._persistence import mark_run_failed as _mark_run_failed

        _durations = None
        try:
            from app.config import get_settings as _get_settings

            if getattr(_get_settings(), "shard_duration_balance", True):
                _durations = await _case_avg_durations(db, [int(c["id"]) for c in case_infos])
        except Exception:  # noqa: BLE001
            _durations = None
        chunks = _split_shards(case_infos, _shard_names, _durations)
        _batch_title = case_infos[0].get("name") or ""
        if len(case_infos) > 1:
            _batch_title = f"{_batch_title} 等{len(case_infos)}个用例"
        from app.services.admission import ensure_batch_admission
        await ensure_batch_admission(db, [int(c["id"]) for c in case_infos], project_id=project_id)

        batch = await crud.create_run_batch(
            db, project_id=project_id, name=_batch_title,
            total_cases=len(case_infos), triggered_by="shard:" + ",".join(_shard_names),
            source=getattr(body, "source", None), source_id=getattr(body, "source_id", None),
        )
        batch.parallelism = len(chunks)
        batch.shard_count = len(chunks)
        if network_profile:
            batch.network_profile = network_profile
        if _ssid is not None:
            batch.storage_state_id = int(_ssid)
        batch.shard_plan = {
            "strategy": "duration_lpt" if _durations else "contiguous",
            "shards": [
                {"agent": _name, "case_ids": [int(_c["id"]) for _c in _infos]}
                for _name, _infos in chunks
            ],
        }
        if _quarantined_skipped:
            batch.quarantined_count = _quarantined_skipped
        await db.commit()

        precreated_map: dict[int, int] = {}
        async with db_mod.AsyncSessionLocal() as _pr_db:
            _precreated = await precreate_pending_runs(
                _pr_db, list(case_ids), batch.id,
                init_case_ids=[], init_policy=init_policy,
            )
            for _cid, _rid, _is_init in _precreated:
                precreated_map[int(_cid)] = int(_rid)

        # 分片索引写进每条 TestRun，报告即可按 shard 展示
        for _si, (_name, _infos) in enumerate(chunks):
            for _info in _infos:
                _rid = precreated_map.get(int(_info["id"]))
                if _rid is None:
                    continue
                await db.execute(
                    text("UPDATE test_runs SET shard_index=:si WHERE id=:rid"),
                    {"si": _si, "rid": _rid},
                )
        await db.commit()

        async def _mark_shard_pending_failed(infos: list, message: str) -> None:
            async with db_mod.AsyncSessionLocal() as _fail_db:
                for _info in infos:
                    _rid = precreated_map.get(int(_info["id"]))
                    if _rid is None:
                        continue
                    _row = await _fail_db.execute(
                        select(_TestRun.status).where(_TestRun.id == _rid)
                    )
                    if _row.scalar_one_or_none() == "pending":
                        await _mark_run_failed(
                            _fail_db, _rid, message, batch_id=batch.id,
                        )
                await _fail_db.commit()

        async def _run_one_on_client(agent_name: str, info: dict, shard_index: int) -> None:
            async with db_mod.AsyncSessionLocal() as _ad_db:
                agent_def = await crud_agent_definition.get_active_by_type(
                    _ad_db, "execution"
                )
                bridge = AgentBridge(agent_manager, _ad_db, agent_def)
                agent_manager._agent_busy.add(agent_name)
                try:
                    await bridge.orchestrate(
                        case_id=info["id"],
                        agent_id=agent_name,
                        goal={
                            "type": "client_exec",
                            "case_id": info["id"],
                            "agent_name": agent_name,
                            "batch_id": batch.id,
                            "shard_index": shard_index,
                            "reuse_browser_session": True,
                            "test_run_id": precreated_map.get(int(info["id"])),
                            "network_profile": network_profile,
                            "storage_state": storage_state,
                            "device_profile": device_profile,
                        },
                        environment_id=body.environment_id,
                        existing_batch_id=batch.id,
                        notify_user_id=getattr(user, "id", None),
                    )
                finally:
                    agent_manager._agent_busy.discard(agent_name)

        _stop_cancelled = False

        async def _shard_worker(agent_name: str, shard_index: int, infos: list) -> None:
            nonlocal _stop_cancelled
            for _i, _info in enumerate(infos):
                from app.services.control_store import wait_if_paused_or_stopped

                if await wait_if_paused_or_stopped(batch.id):
                    if not _stop_cancelled:
                        _stop_cancelled = True
                        async with db_mod.AsyncSessionLocal() as _stop_db:
                            await crud.cancel_remaining_batch_runs(
                                _stop_db, batch.id, message="用户停止执行",
                            )
                            await _stop_db.commit()
                    return
                try:
                    await _run_one_on_client(agent_name, _info, shard_index)
                except Exception as exc:  # noqa: BLE001 - 单分片中断只影响本片
                    logger.exception(
                        "分片客户端执行失败 agent=%s batch=%s", agent_name, batch.id,
                    )
                    await _mark_shard_pending_failed(
                        infos[_i:], f"分片客户端 {agent_name} 执行中断: {exc}",
                    )
                    return

        async def _run_sharded() -> None:
            try:
                await _asyncio.gather(*(
                    _shard_worker(_name, _si, _infos)
                    for _si, (_name, _infos) in enumerate(chunks)
                ))
            finally:
                await _ec_shard.clear_batch(batch.id)
                try:
                    async with db_mod.AsyncSessionLocal() as _fin_db:
                        _row = await _fin_db.execute(
                            select(db_models.RunBatch).where(db_models.RunBatch.id == batch.id)
                        )
                        _b = _row.scalar_one_or_none()
                        _was_open = bool(_b is not None and _b.finished_at is None)
                        if _b is not None:
                            if _b.status not in ("cancelled", "paused") and _b.finished_at is None:
                                _b.finished_at = _tz_now_shard()
                            await crud._compute_batch_status(_fin_db, _b)
                            await _fin_db.commit()
                            try:
                                from app.services.quality_flaky import on_batch_finished
                                await on_batch_finished(_fin_db, _b.id)
                            except Exception:
                                logger.warning("Flaky 回调失败 batch=%s", _b.id, exc_info=True)
                        _uid = getattr(user, "id", None)
                        if _uid and _was_open:
                            await notify_batch_completed(batch.id, _uid)
                except Exception:
                    logger.warning("分片批次收尾失败 batch=%s", batch.id, exc_info=True)

        from app.services.notifications import notify_batch_completed

        _task = _asyncio.create_task(_run_sharded())
        await _ec_shard.register_batch_task(batch.id, _task)

        def _on_shard_done(t: _asyncio.Task) -> None:
            _exc = t.exception()
            if _exc:
                logger.error("分片批次任务失败 batch=%s: %s", batch.id, _exc)

        _task.add_done_callback(_on_shard_done)
        return {
            "message": f"{len(case_infos)} case(s) sharded across {len(chunks)} client agent(s)",
            "batch_id": batch.id,
            "shard_count": len(chunks),
            "shards": [
                {"agent": _name, "case_ids": [int(_c["id"]) for _c in _infos]}
                for _name, _infos in chunks
            ],
            "backend": body.backend,
        }

    # 跨 worker：无本机 WS → pending 队列
    if not agents or agent is None:
        from app.db_models import RunBatch

        reuse_session = len(exec_queue) > 1
        from app.tz import now as _tz_now_batch

        try:
            from app.services.worker_registry import WORKER_ID as _WORKER_ID
        except Exception:  # noqa: BLE001
            _WORKER_ID = None
        batch = RunBatch(
            status="running",
            project_id=project_id,
            total_cases=len(exec_queue),
            started_at=_tz_now_batch(),
            triggered_by=agent_name,
            source=getattr(body, "source", None),
            source_id=getattr(body, "source_id", None),
            quarantined_count=_quarantined_skipped,
            owner_worker_id=_WORKER_ID,
        )
        db.add(batch)
        await db.commit()
        await db.refresh(batch)
        if dataset_plan.total_groups:
            batch.dataset_total = dataset_plan.total_groups
            await db.commit()
            from app.auth import log_audit

            await log_audit(
                db,
                getattr(user, "id", None),
                "batch.dataset_override",
                details={
                    "batch_id": batch.id,
                    "case_ids": [int(c) for c in case_ids],
                    "dataset_id": getattr(body, "dataset_id", None),
                    "mode": getattr(body, "dataset_mode", None),
                    "loop_count": getattr(body, "loop_count", None),
                    "dataset_fail_fast": getattr(body, "dataset_fail_fast", None),
                    "groups": dataset_plan.total_groups,
                },
            )

        queued = []
        for seq, (cid, is_init, group, row) in enumerate(exec_queue):
            tc = await crud.get_test_case(db, cid)
            if tc:
                await _create_pending_execution(
                    db, cid, agent_name, active_agent_def,
                    batch_id=batch.id, user_id=getattr(user, "id", None),
                    environment_id=body.environment_id,
                    is_init=is_init, seq=seq,
                    reuse_browser_session=reuse_session,
                    dataset_group=group,
                    dataset_row=row,
                )
                queued.append(cid)
        if queued:
            return {
                "status": "queued",
                "case_ids": queued,
                "agent_name": agent_name,
                "backend": body.backend,
                "message": f"{len(queued)} cases queued for batch #{batch.id} (policy={init_policy})",
            }
        raise HTTPException(status_code=400, detail="No test cases to queue")

    logger.info(
        "Client batch order (%s slots, policy=%s): %s",
        len(case_infos),
        init_policy,
        [(c["id"], c["name"], "init" if c["is_init"] else "main") for c in case_infos],
    )

    _batch_name = case_infos[0].get("name") or ""
    if len(case_infos) > 1:
        _batch_name = f"{_batch_name} 等{len(case_infos)}个用例"
    from app.services.admission import ensure_batch_admission
    await ensure_batch_admission(db, [int(c["id"]) for c in case_infos], project_id=project_id)

    batch = await crud.create_run_batch(
        db, project_id=project_id, name=_batch_name,
        total_cases=len(case_infos), triggered_by=getattr(user, "username", None),
        source=getattr(body, "source", None), source_id=getattr(body, "source_id", None),
    )
    if network_profile:
        batch.network_profile = network_profile
        await db.commit()
    if _ssid is not None:
        batch.storage_state_id = int(_ssid)
        await db.commit()
    if dataset_plan.total_groups:
        batch.dataset_total = dataset_plan.total_groups
        await db.commit()
    if _quarantined_skipped:
        batch.quarantined_count = _quarantined_skipped
        await db.commit()

    precreated_map: dict[tuple[int, int | None], int] = {}
    async with db_mod.AsyncSessionLocal() as _pr_db:
        if dataset_rows:
            _precreated = await precreate_dataset_runs(
                _pr_db, list(case_ids), batch.id,
                init_case_ids=list(init_case_ids), init_policy=init_policy,
                dataset_rows=dataset_rows,
            )
            for _cid, _rid, _is_init, _group, _row in _precreated:
                precreated_map[(int(_cid), _group)] = int(_rid)
        else:
            _precreated = await precreate_pending_runs(
                _pr_db, list(case_ids), batch.id,
                init_case_ids=list(init_case_ids), init_policy=init_policy,
            )
            for _cid, _rid, _is_init in _precreated:
                precreated_map[(int(_cid), None)] = int(_rid)

    async def _run_batch() -> None:
        from app import execution_control
        from app.services.notifications import notify_batch_completed
        from app.tz import now as tz_now
        from core.runner import save_run_results

        _stopped_by_user = False
        try:
            for idx, info in enumerate(case_infos):
                from app.services.control_store import wait_if_paused_or_stopped

                if await wait_if_paused_or_stopped(batch.id):
                    _stopped_by_user = True
                    logger.info("Batch %s stopped — abort remaining cases", batch.id)
                    async with db_mod.AsyncSessionLocal() as _stop_db:
                        await crud.cancel_remaining_batch_runs(
                            _stop_db, batch.id, message="用户停止执行",
                        )
                        await _stop_db.commit()
                    break

                case_id = info["id"]
                reuse_session = len(case_infos) > 1

                try:
                    from core.agent_ota import should_use_ota_agent

                    async with db_mod.AsyncSessionLocal() as _ad_db:
                        agent_def = await crud_agent_definition.get_active_by_type(
                            _ad_db, "execution",
                        )
                        if not should_use_ota_agent(agent_def):
                            await save_run_results(
                                case_id, "failed", tz_now(), tz_now(), 0.0,
                                None, None,
                                [{"level": "error", "message": _OTA_AGENT_REQUIRED}],
                                batch_id=batch.id,
                                is_init=info.get("is_init", False),
                            )
                            if info.get("is_init"):
                                break
                            continue
                        bridge = AgentBridge(agent_manager, _ad_db, agent_def)
                        agent_manager._agent_busy.add(agent.id)
                        try:
                            await bridge.orchestrate(
                                case_id=case_id,
                                agent_id=agent_name,
                                goal={
                                    "type": "client_exec",
                                    "case_id": case_id,
                                    "agent_name": agent_name,
                                    "batch_id": batch.id,
                                    "seq": idx,
                                    "is_init": info.get("is_init", False),
                                    "reuse_browser_session": reuse_session,
                                    "dataset_group": info.get("dataset_group"),
                                    "dataset_row": info.get("dataset_row"),
                                    "test_run_id": precreated_map.get(
                                        (int(case_id), info.get("dataset_group"))
                                    ),
                                    "network_profile": network_profile,
                                    "storage_state": storage_state,
                                    "device_profile": device_profile,
                                },
                                environment_id=body.environment_id,
                                existing_batch_id=batch.id,
                                notify_user_id=getattr(user, "id", None),
                            )
                        finally:
                            agent_manager._agent_busy.discard(agent.id)
                except Exception:
                    logger.exception("AgentBridge failed for batch case %s", case_id)
                    if info.get("is_init"):
                        logger.warning(
                            "Init case %s failed — abort remaining %s case(s) in batch",
                            case_id, len(case_infos) - idx - 1,
                        )
                        for remaining in case_infos[idx + 1:]:
                            await save_run_results(
                                remaining["id"], "failed", tz_now(), tz_now(), 0.0,
                                None, None,
                                [{
                                    "level": "error",
                                    "message": f"因初始化用例 {case_id} 失败而跳过",
                                }],
                                batch_id=batch.id,
                                is_init=remaining.get("is_init", False),
                            )
                        break

        finally:
            from app import execution_control as _ec
            await _ec.clear_batch(batch.id)

        async with db_mod.AsyncSessionLocal() as _db:
            _result = await _db.execute(
                select(db_models.RunBatch).where(db_models.RunBatch.id == batch.id)
            )
            _b = _result.scalar_one_or_none()
            if _b:
                if _b.status not in ("cancelled", "paused") and _b.finished_at is None:
                    _b.finished_at = tz_now()
                await crud._compute_batch_status(_db, _b)
                await _db.commit()
                try:
                    from app.services.quality_flaky import on_batch_finished
                    await on_batch_finished(_db, _b.id)
                except Exception:
                    logger.warning("Flaky 恢复回调失败 batch=%s", _b.id, exc_info=True)
                _uid2 = getattr(user, "id", None)
                if _uid2 and not _stopped_by_user:
                    _asyncio.create_task(notify_batch_completed(_b.id, _uid2))

    from app import execution_control as _ec_reg
    _task = _asyncio.create_task(_run_batch())
    await _ec_reg.register_batch_task(batch.id, _task)

    async def _on_batch_done(t: _asyncio.Task) -> None:
        from app.tz import now as tz_now
        exc = t.exception()
        if exc:
            logger.error("Client agent batch-run task failed: %s", exc)
            try:
                from app import db_models as _dm
                async with db_mod.AsyncSessionLocal() as _db:
                    _result = await _db.execute(
                        select(_dm.RunBatch).where(_dm.RunBatch.id == batch.id)
                    )
                    _b = _result.scalar_one_or_none()
                    if _b and _b.status in ("running", "pending"):
                        _b.status = "failed"
                        _b.finished_at = tz_now()
                        await _db.commit()
            except Exception:
                logger.warning("Failed to mark batch %s as failed", batch.id, exc_info=True)

    _task.add_done_callback(lambda t: _asyncio.ensure_future(_on_batch_done(t)))

    return {
        "message": f"{len(case_ids)} case(s) running on client agent {agent.name}",
        "batch_id": batch.id,
        "backend": body.backend,
    }
