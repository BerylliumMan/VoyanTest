# core/runner/_orchestrator.py
"""用例编排层 — 创建浏览器/MCP 实例，调度单用例或批量执行。

职责：
    1. 单用例执行入口（run_test_case）— 创建 / 销毁浏览器
    2. 批量执行入口（run_batch_test_cases）— 共享浏览器 + 预创建
       pending TestRun + 统一批次跟踪

UI 用例仅走 AgentRunner OTA（run_test_case_via_agent）；OTA Agent 未就绪
（无启用工具）时明确失败，不回退 legacy MCP / browser_use。
API 用例（case_kind=api）短路到接口执行器。

DB 操作的 SQL 细节已经下沉到 core.runner._persistence（mark_run_failed
/ precreate_pending_runs / update_run_on_completion），本模块只负责
协调浏览器/用例循环 + 批量跟踪。
"""
import json
import logging
import os
import shutil

from sqlalchemy.exc import SQLAlchemyError

from app.tz import now as tz_now

from app import crud
from app.database import AsyncSessionLocal

from core.runner._api_execution import run_api_case_server
from core.runner._persistence import (
    build_batch_execution_queue,
    build_dataset_execution_queue,
    mark_run_failed,
    mark_run_skipped,
    precreate_dataset_runs,
    precreate_pending_runs,
    save_run_results,
)

from core.agent_runner.runner import AgentRunner
from core.llm_wrapper import create_openai_client
from core.agent_ota import should_use_ota_agent

logger = logging.getLogger(__name__)

_OTA_NOT_READY_MSG = (
    "OTA Agent 未就绪：请配置并启用 execution AgentDefinition 的工具列表；"
    "服务端 UI 执行已不再回退 legacy MCP / browser_use。"
)


class DatasetExecutionError(ValueError):
    """039：数据集预检失败（消息可读，应在创建批次前抛出）。"""

    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        super().__init__("；".join(self.errors[:5]) or "数据集预检失败")


# ---------------------------------------------------------------------------
# 批量跟踪 helper（只在 _orchestrator 内复用，不下沉到 _persistence，
# 因为它依赖 precreated_run_ids 这一批处理特有的状态）
# ---------------------------------------------------------------------------


async def _record_batch_case_failure(
    db,
    run_id: int | None,
    batch_id: int,
    message: str,
) -> None:
    """批量执行中单条用例抛异常时，把预创建的 TestRun 标记为 failed。"""
    if run_id:
        await mark_run_failed(db, run_id, message, batch_id=batch_id)


# ---------------------------------------------------------------------------
# AgentRunner 条件分发的辅助函数（T011）
# ---------------------------------------------------------------------------


async def _synthesize_and_persist_compiled_script(
    *,
    db,
    tc,
    case_id: int,
    steps: list,
    goal_text: str,
    journal: list[dict],
    llm_client,
    model: str | None,
    base_url: str | None,
) -> None:
    """服务端 OTA 跑通后固化脚本（失败不影响用例结果，只记日志）。

    与 AgentBridge._synthesize_compiled_script 同一套合成器与落库字段；
    steps 由 ORM 转 dict（合成器按 dict 读取）。
    """
    try:
        if not journal:
            logger.info("固化跳过 case=%s（无成功动作日志）", case_id)
            return
        from core.compiled_script import persist_compiled_script, steps_content_hash
        from core.script_synthesize import case_requires_run_script, case_is_parameterized, synthesize_playwright_script

        # 036+：含诊断脚本步骤的用例不固化（Playwright 脚本无法忠实覆盖 run_script）
        _steps_dicts = [
            {
                "step_order": int(getattr(s, "step_order", 0) or 0),
                "description": getattr(s, "description", "") or "",
            }
            for s in (steps or [])
        ]
        # 039：参数化用例不固化（用某一组数据固化的脚本跑其他组会失真）
        if case_is_parameterized(_steps_dicts) or getattr(tc, "parameters", None):
            logger.info("固化跳过 case=%s（参数化用例）", case_id)
            return
        if case_requires_run_script(_steps_dicts):
            logger.info("固化跳过 case=%s（含诊断脚本步骤）", case_id)
            return

        # 模型名必须非空（实测：空串直接 400 required model）——沿用执行 Agent 的解析链
        resolved_model = model
        if not (isinstance(resolved_model, str) and resolved_model.strip()):
            try:
                # 与 AgentBridge 同一解析链（core.llm_wrapper._resolve_config）
                from core.llm_wrapper import _resolve_config as _llm_resolve_config

                _, _, resolved_model = await _llm_resolve_config(agent_type="execution")
            except Exception:  # noqa: BLE001 - 解析失败保持原样，交由下方空值分支处理
                logger.debug("固化：模型解析失败，沿用原值", exc_info=True)
        if not (isinstance(resolved_model, str) and resolved_model.strip()):
            logger.info("固化跳过 case=%s（未解析到模型名）", case_id)
            return

        steps_payload = [
            {
                "step_order": int(getattr(s, "step_order", 0) or 0),
                "description": getattr(s, "description", "") or "",
                "parsed_result": (getattr(s, "parsed_result", None) or ""),
            }
            for s in (steps or [])
        ]
        # 补 checklist 映射：合成器把「无 checklist_index 的条目」当噪声全部丢弃
        # （实测 journal=5 全被 dropped_noise）——与 AgentBridge 的收集逻辑对齐。
        try:
            from core.agent_bridge import pick_checklist_index

            covered: set[int] = set()
            for entry in journal:
                idx = entry.get("checklist_index") or pick_checklist_index(
                    steps_payload, covered, entry
                )
                if idx is None:
                    continue
                covered.add(int(idx))
                entry["checklist_index"] = int(idx)
                entry.setdefault("checklist_note", f"Step {idx}")
        except Exception:  # noqa: BLE001 - 映射失败不阻断（合成器会按噪声丢弃）
            logger.debug("固化：checklist 映射构建跳过", exc_info=True)

        script = await synthesize_playwright_script(
            client=llm_client,
            model=resolved_model,
            case_id=case_id,
            case_name=getattr(tc, "name", "") or f"Case #{case_id}",
            goal_text=goal_text,
            journal=journal,
            steps=steps_payload,
            base_url=base_url,
        )
        if not script or not script.strip():
            logger.info("固化产出为空 case=%s", case_id)
            return
        persist_compiled_script(tc, script=script, steps_hash=steps_content_hash(steps_payload))
        await db.commit()
        logger.info(
            "固化脚本已生成 case=%s bytes=%s（journal=%s）",
            case_id, len(script), len(journal),
        )
    except Exception:  # noqa: BLE001 - 固化失败绝不影响用例结果
        logger.warning("固化脚本生成失败 case=%s（忽略）", case_id, exc_info=True)


async def _should_use_agent_runner(agent_def) -> bool:
    """兼容旧调用；逻辑见 ``core.agent_ota.should_use_ota_agent``。"""
    return should_use_ota_agent(agent_def)


async def _fail_ota_unavailable(
    case_id: int,
    message: str,
    *,
    batch_id: int | None = None,
    run_id: int | None = None,
) -> dict:
    """OTA 不可用时写入 failed TestRun 并返回明确失败结果。"""
    start_time = tz_now()
    end_time = start_time
    logs = [{
        "step_id": None,
        "level": "CRITICAL",
        "message": message,
        "screenshot_path": None,
    }]
    try:
        saved_run_id = await save_run_results(
            case_id, "failed", start_time, end_time, 0.0,
            None, None, logs,
            batch_id=batch_id,
            run_id=run_id,
        )
    except Exception:
        logger.exception("写入 OTA 不可用失败记录失败 case_id=%s", case_id)
        saved_run_id = run_id
    return {
        "case_id": case_id,
        "status": "failed",
        "error": message,
        "run_id": saved_run_id,
        "batch_id": batch_id,
    }


async def _run_harness_case_in_batch(
    *,
    case_id: int,
    rendered_steps: list[dict],
    batch_id: int | None,
    run_id: int | None,
    environment_id: int | None,
    base_url: str | None,
    db,
    project_id: int | None = None,
    case_name: str = "",
) -> dict | None:
    """084：批次内单条 UI 用例走 Harness 内核。

    返回兼容 OTA 的结果字典；不满足条件（开关关闭/动作不支持）返回 None 由调用方回退。
    """
    from app.config import get_settings
    from core.harness.context import RunContext, new_run_id
    from core.harness.graph import compile_case_steps
    from core.harness.runner import HarnessRunner

    settings = get_settings()
    if not bool(getattr(settings, "harness_ui_enabled", False)):
        return None
    if not rendered_steps:
        return None

    steps: list[dict] = []
    for idx, s in enumerate(rendered_steps, start=1):
        ss = s.get("structured_step")
        if isinstance(ss, str):
            try:
                import json as _json

                ss = _json.loads(ss)
            except Exception:  # noqa: BLE001
                ss = {}
        steps.append({
            "order": int(s.get("step_order") or idx),
            "description": s.get("description") or "",
            "expected_result": s.get("parsed_result") or "",
            "structured_step": ss or {},
        })

    graph = compile_case_steps(steps)
    if not graph.nodes or any(not n.supported for n in graph.nodes):
        return None

    env = None
    cookies: list[dict] = []
    env_base = base_url or ""
    if environment_id:
        try:
            from app.crud.environment import get_environment_for_project

            env = await get_environment_for_project(db, environment_id, project_id)
            if env is not None:
                cookies = list(env.cookies or [])
                env_base = env_base or env.base_url or ""
        except Exception:  # noqa: BLE001
            logger.debug("harness 环境查询失败 environment_id=%s", environment_id, exc_info=True)

    # 089：Harness 执行可能长时间等待（审批/工具重试）。执行前释放批次 DB 连接，
    # 避免批次会话在等待期间 idle-in-transaction，阻塞 DDL/迁移/其他事务。
    # expire_on_commit=False（app.database），已加载对象属性仍可安全读取。
    if db is not None:
        try:
            await db.commit()
        except Exception:  # noqa: BLE001 - 释放失败不影响执行
            logger.warning("Harness 执行前释放批次 DB 连接失败", exc_info=True)
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001
                pass

    harness_run_id = new_run_id()
    artifacts = os.path.join("reports", f"harness_{batch_id or 'single'}_{case_id}_{harness_run_id}")
    context = RunContext(
        run_id=harness_run_id,
        case_id=case_id,
        case_name=case_name,
        project_id=project_id or 0,
        user_id=0,
        environment_id=environment_id,
        base_url=env_base,
        browser="chromium",
        headless=True,
        cookies=cookies,
        max_steps=int(getattr(settings, "harness_max_steps", 50)),
        timeout_s=int(getattr(settings, "harness_timeout_s", 300)),
        artifacts_dir=artifacts,
        steps_total=len(graph),
    )
    start_time = tz_now()
    runner = HarnessRunner(context, graph)
    summary = await runner.run()
    end_time = tz_now()
    case_status = "passed" if context.status == "FINISHED" else "failed"
    order_to_step_id = {
        int(s.get("step_order") or 0): s.get("step_id")
        for s in rendered_steps
        if isinstance(s, dict)
    }
    logs: list[dict] = []
    for node in graph.nodes:
        ok = node.status == "DONE"
        logs.append({
            "step_id": order_to_step_id.get(node.order),
            "step_order": node.order,
            "level": "INFO" if ok else "ERROR",
            "message": f"{node.order}. {node.description or node.action}"
                       + ("" if ok else f" 失败: {node.error or '未知错误'}"),
            "screenshot_path": (node.evidence[0] if node.evidence else None),
        })
    # 084：写 harness 自己的 report.json，报告页优先读文件（步骤序号/截图/耗时）
    report_path = os.path.join(artifacts, "report.json")
    try:
        report_steps = []
        for node in graph.nodes:
            ok = node.status == "DONE"
            report_steps.append({
                "step_order": node.order,
                "step_number": node.order,
                "description": f"{node.order}. {node.description or node.action}",
                "step_description": node.description or node.action,
                "success": ok,
                "status": "passed" if ok else "failed",
                "screenshot_path": (node.evidence[0] if node.evidence else None),
                "duration": round(float(node.duration or 0), 3),
                "error": None if ok else (node.error or "执行失败"),
            })
        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump({
                "case_id": case_id,
                "batch_id": batch_id,
                "run_id": context.run_id,
                "status": case_status,
                "steps": report_steps,
                "summary": summary,
            }, fh, ensure_ascii=False, indent=2)
    except Exception:  # noqa: BLE001
        logger.warning("harness report.json 写入失败 case_id=%s", case_id, exc_info=True)
        report_path = None

    saved_run_id = run_id
    try:
        saved_run_id = await save_run_results(
            case_id, case_status, start_time, end_time,
            (end_time - start_time).total_seconds(),
            report_path, None, logs,
            batch_id=batch_id,
            run_id=run_id,
        )
    except Exception:  # noqa: BLE001
        logger.exception("harness 写入 TestRun 失败 case_id=%s", case_id)
    return {
        "case_id": case_id,
        "status": case_status,
        "agent_run_id": None,
        "run_id": saved_run_id,
        "batch_id": batch_id,
        "turns_used": 0,
        "result": summary,
        "error": context.error,
    }


async def run_test_case_via_agent(
    case_id: int,
    mcp_manager,
    db,
    agent_def,
    *,
    llm_client=None,
    base_url: str | None = None,
    batch_id: int | None = None,
    run_id: int | None = None,
    dataset_group: int | None = None,
    dataset_row: dict | None = None,
    env_values: dict | None = None,
    environment_id: int | None = None,
    # 074：批次级网络模拟档位（离线/延迟/Mock）；每条 UI 用例前幂等应用
    network_profile: dict | None = None,
    # 075：批次级登录态（storage_state），每条 UI 用例前注入
    storage_state: dict | None = None,
    # 076：批次级移动设备仿真
    device_profile: dict | None = None,
) -> dict | None:
    """使用 AgentRunner OTA 循环执行单条测试用例。

    通过 AgentRunner 让 LLM 自主规划并执行；目标描述会包含用例步骤，
    并写入 TestRun / 批次计数。

    Returns:
        执行结果字典，或 None（表示 AgentRunner 路径不可用，调用方应明确失败）
    """
    # 097：批次 UI 路径同样优先识别 Harness 固化用例
    try:
        _replay_tc = await crud.get_test_case(db, case_id)
        if _replay_tc is not None:
            from app.services.harness_solidify import validate_solidified_case

            _replay_spec = validate_solidified_case(_replay_tc)
            if _replay_spec is not None:
                from core.agent_harness.replay import replay_case

                return await replay_case(
                    case_id,
                    _replay_tc,
                    _replay_spec,
                    base_url=base_url,
                    environment_id=environment_id,
                    batch_id=batch_id,
                    run_id=run_id,
                )
    except Exception:  # noqa: BLE001
        logger.warning("固化用例回放检查失败，回退 AgentRunner case_id=%s", case_id, exc_info=True)

    if not await _should_use_agent_runner(agent_def):
        return None

    # 074：应用批次网络档位（无档位时清理上一条遗留设置）
    try:
        from core.network_profile import apply_or_reset as _apply_network_profile

        await _apply_network_profile(mcp_manager, network_profile)
    except Exception:  # noqa: BLE001 - 网络档位失败不阻断用例
        logger.warning("应用网络档位失败 (case_id=%s)", case_id, exc_info=True)
    # 076：应用移动设备仿真（视口/CDP 指标）
    if device_profile:
        try:
            from core.device_emulation import apply_device_profile as _apply_device_profile

            await _apply_device_profile(mcp_manager, device_profile)
        except Exception:  # noqa: BLE001
            logger.warning("应用设备仿真失败 (case_id=%s)", case_id, exc_info=True)
    # 075：注入登录态（cookies/localStorage）
    if storage_state:
        try:
            from core.storage_state import apply_storage_state as _apply_storage_state

            await _apply_storage_state(mcp_manager, storage_state)
        except Exception:  # noqa: BLE001
            logger.warning("注入登录态失败 (case_id=%s)", case_id, exc_info=True)

    start_time = tz_now()
    goal_text = str(agent_def.goal or "执行测试用例")
    steps: list = []
    rendered_steps: list[dict] = []
    _case_name = ""
    _case_project_id = 0
    try:
        tc = await crud.get_test_case(db, case_id)
        if tc:
            _case_name = tc.name or ""
            _case_project_id = int(getattr(tc, "project_id", 0) or 0)
            goal_text = f"测试用例: {tc.name}"
            if tc.description:
                goal_text += f"\n描述: {tc.description}"
            steps = list(getattr(tc, "steps", None) or [])
            steps.sort(key=lambda s: getattr(s, "step_order", 0) or 0)
            if dataset_row is not None or env_values:
                from core.dataset_variables import discover_parameters, render_steps

                merged = {**(env_values or {}), **(dataset_row or {})}
                rendered_steps = render_steps(steps, merged)
                missing = discover_parameters(rendered_steps)
                if missing:
                    message = (
                        "参数未提供："
                        + "、".join(missing)
                        + "（请在当前环境变量中配置；执行前已拦截）"
                    )
                    return await _fail_ota_unavailable(
                        case_id, message, batch_id=batch_id, run_id=run_id,
                    )
            else:
                rendered_steps = [
                    {
                        "step_id": getattr(s, "id", None),
                        "step_order": int(getattr(s, "step_order", 0) or 0),
                        "description": getattr(s, "description", "") or "",
                        "parsed_result": getattr(s, "parsed_result", None) or "",
                        "structured_step": getattr(s, "structured_step", None),
                    }
                    for s in steps
                ]
            if rendered_steps:
                goal_text += (
                    "\n\n请严格按以下测试步骤执行（可观测预期写在括号内）。"
                    "步骤如标注「绑定元素 ID」，操作时请在 tool_call 中传 element_id=<ID>，"
                    "由系统按元素库候选链解析唯一元素；不要自行编造 CSS。"
                )
                for s in rendered_steps:
                    line = f"\n{s.get('step_order', '?')}. {s.get('description', '') or ''}"
                    expected = (s.get("parsed_result") or "").strip()
                    if expected:
                        line += f"（预期: {expected}）"
                    _ss = s.get("structured_step")
                    if isinstance(_ss, dict) and _ss.get("element_id"):
                        line += f"（绑定元素 ID: {_ss.get('element_id')}）"
                    goal_text += line
    except Exception as exc:
        logger.warning("查询测试用例 %s 信息失败: %s", case_id, exc)

    # 084：批次 UI 主路径可选走 Harness（配置开关；基础设施异常回退 OTA）
    try:
        from app.config import get_settings as _gs_h

        _harness_settings = _gs_h()
        if (bool(getattr(_harness_settings, "harness_ui_enabled", False))
                and rendered_steps
                and not dataset_row and not network_profile
                and not device_profile and not storage_state):
            _harness_result = await _run_harness_case_in_batch(
                case_id=case_id,
                rendered_steps=rendered_steps,
                batch_id=batch_id,
                run_id=run_id,
                environment_id=environment_id,
                base_url=base_url,
                db=db,
                project_id=_case_project_id,
                case_name=_case_name,
            )
            if _harness_result is not None:
                return _harness_result
    except Exception:  # noqa: BLE001 - harness 任何异常回退 OTA
        logger.warning("harness 批次执行异常，回退 OTA (case_id=%s)", case_id, exc_info=True)

    if llm_client is None:
        try:
            llm_client = await create_openai_client(agent_type="execution")
        except Exception:
            logger.exception("无法创建 AgentRunner LLM 客户端")
            return None

    model = (agent_def.llm_config or {}).get("model") or None
    if isinstance(model, str) and not model.strip():
        model = None

    from app.crud.agent_run import create_agent_run, update_agent_run_status
    from app.models.schemas import AgentRunCreate

    _env_meta = {}
    if environment_id:
        try:
            from app.crud.environment import get_environment_for_project

            _env = await get_environment_for_project(db, environment_id, _case_project_id or None)
            if _env is not None:
                _env_meta = {"environment_id": _env.id, "environment_name": _env.name}
        except Exception:
            logger.debug("environment metadata lookup failed", exc_info=True)

    run = await create_agent_run(db, AgentRunCreate(
        agent_definition_id=agent_def.id,
        case_id=case_id,
        goal={
            "goal": goal_text,
            "case_id": case_id,
            "batch_id": batch_id,
            "test_run_id": run_id,
            "dataset_group": dataset_group,
            **_env_meta,
        },
    ))
    await update_agent_run_status(db, run.id, "running")

    # B2：运行证据目录 + 视频录制（默认关，exec_video_evidence；失败静默降级）
    evidence_dir = os.path.join(
        "reports", f"agent_{run.id}_{tz_now().strftime('%Y%m%d_%H%M%S')}", "evidence",
    )
    # 037 US3：失败现场截图目录（报告步骤附图）
    screenshot_dir = os.path.join(os.path.dirname(evidence_dir), "screenshots")
    video_state: dict = {"started": False, "filename": None}
    try:
        from app.config import get_settings as _gs_v

        if bool(getattr(_gs_v(), "exec_video_evidence", False)):
            from core.run_evidence import start_video_via_caller

            _fname = f"vt_run_{run.id}_{tz_now().strftime('%H%M%S')}.webm"
            if await start_video_via_caller(
                lambda t, a: mcp_manager.call_tool(t, a), _fname,
            ):
                video_state.update(started=True, filename=_fname)
    except Exception:
        logger.debug("视频证据启动跳过", exc_info=True)

    # 045：把固化定位信息一并交给执行器（此前只传描述，服务端永远拿不到固化数据）
    _steps_by_order = {
        int(getattr(o, "step_order", 0) or 0): o for o in (steps or [])
    }
    _case_steps: list[dict] = []
    for s in (rendered_steps or []):
        _order = int(s.get("step_order", 0) or 0)
        _orm = _steps_by_order.get(_order)
        _case_steps.append({
            "step_order": _order,
            "description": s.get("description", "") or "",
            "parsed_result": s.get("parsed_result") or "",
            "structured_step": s.get("structured_step") or getattr(_orm, "structured_step", None),
            "learned_locator": getattr(_orm, "learned_locator", None),
            "cacheable": bool(getattr(_orm, "cacheable", True)),
        })

    runner = AgentRunner(
        mcp_manager=mcp_manager,
        case_steps=_case_steps,
        goal=goal_text,
        llm_client=llm_client,
        model=model,
        base_url=base_url,
        db=db,
        run_id=run.id,
        batch_id=batch_id,
        evidence_dir=evidence_dir,
        screenshot_dir=screenshot_dir,
    )

    try:
        ota_result = await runner.run()
    except Exception as exc:  # noqa: BLE001
        logger.exception("AgentRunner 执行异常 (case_id=%s)", case_id)
        # 会话可能因中途落库失败（flush 异常）被污染，先回滚再落状态，
        # 否则 update_agent_run_status / mark_run_failed 会连锁失败、run 卡在 pending。
        try:
            await db.rollback()
        except Exception:
            logger.debug("rollback after runner exception failed", exc_info=True)
        ota_result = {
            "status": "error",
            "turns_used": 0,
            "error": str(exc),
            "result": None,
        }

    final_status = ota_result.get("status", "failed")
    try:
        await update_agent_run_status(
            db, run.id, final_status,
            result=ota_result,
            turns_used=ota_result.get("turns_used", 0),
            error=ota_result.get("error"),
        )
    except Exception:  # noqa: BLE001 - 落状态失败不能阻断用例失败结论
        logger.exception("update_agent_run_status failed (case_id=%s)", case_id)
        try:
            await db.rollback()
        except Exception:
            logger.debug("rollback after status update failure failed", exc_info=True)

    case_status = (
        "passed"
        if final_status in ("success", "passed", "completed", "ok")
        else "failed"
    )
    end_time = tz_now()
    summary_row = {
        "step_id": None,
        "level": "INFO" if case_status == "passed" else "ERROR",
        "message": (
            f"AgentRunner 完成: status={final_status}, "
            f"turns={ota_result.get('turns_used', 0)}"
            + (f", error={ota_result.get('error')}" if ota_result.get("error") else "")
        ),
        "screenshot_path": None,
    }
    # 报告步骤口径（2026-10-16 用户实测：OTA 路径展开用例应显示**用例步骤**而非原始动作行）：
    #   用例步骤行（覆盖/失败/未执行）+ 页面 API（fetch）证据行；无用例步骤时工具行兜底；
    #   最后回退摘要行。
    logs: list[dict] = []
    tool_rows: list[dict] = []
    try:
        from core.step_logs import build_step_logs_from_tool_calls

        tool_rows = await build_step_logs_from_tool_calls(db, run.id)
    except Exception:
        logger.debug("构建步骤日志失败，回退摘要行", exc_info=True)
    if steps:
        from core.step_logs import build_case_step_logs

        case_steps = [
            {
                "step_order": int(s.get("step_order", 0) or 0),
                "description": s.get("description", "") or "",
            }
            for s in (rendered_steps or steps)
        ]
        logs = build_case_step_logs(
            case_steps,
            ota_result.get("covered_orders") or [],
            case_status == "passed",
            ota_result.get("error"),
            screenshots=getattr(runner, "step_screenshots", None),
        )
        from core.step_logs import (
            fetch_evidence_rows,
            merge_fetch_evidence_into_steps,
            script_evidence_rows,
        )

        logs += merge_fetch_evidence_into_steps(
            logs, fetch_evidence_rows(tool_rows),
            list(getattr(runner, "journal", None) or []),
        )
        # 036+：诊断脚本证据行（执行中写代码取证；标题/耗时/计数）
        logs += script_evidence_rows(tool_rows)
        # 037 US3：失败步骤附带现场截图（服务端链；客户端链由 bridge 的 resolve_screenshot 提供）
        if case_status != "passed" and getattr(runner, "last_failure_screenshot", None):
            _shot = os.path.relpath(runner.last_failure_screenshot).replace(os.sep, "/")
            for _row in logs:
                if str(_row.get("level") or "").lower() in ("error", "critical"):
                    _row["screenshot_path"] = _shot
                    break
    else:
        logs = tool_rows
    if not logs:
        logs = [summary_row]

    # 054：通过时也落一张最终页面截图，供视觉基线/回归使用（失败已有现场截图）
    if case_status == "passed":
        try:
            from core.ota_cursor import capture_screenshot_b64
            _mgr = getattr(runner, "_mcp_manager", None)
            _b64 = await capture_screenshot_b64(_mgr) if _mgr is not None else None
            _dir = getattr(runner, "_screenshot_dir", None)
            if _b64 and _dir:
                import base64 as _b64mod
                import os as _os
                _raw = str(_b64)
                if _raw.startswith("data:"):
                    _raw = _raw.split(",", 1)[-1]
                _os.makedirs(_dir, exist_ok=True)
                _path = _os.path.join(_dir, "turn_final.png")
                with open(_path, "wb") as _fh:
                    _fh.write(_b64mod.b64decode(_raw))
                _final_shot = _os.path.relpath(_path).replace(_os.sep, "/")
                if logs and not logs[0].get("screenshot_path"):
                    logs[0]["screenshot_path"] = _final_shot
                else:
                    # 逐步截图已覆盖首步：最终图单独成行，供视觉基线使用且不覆盖步骤图
                    logs.append({
                        "step_id": None,
                        "level": "info",
                        "message": "最终页面截图（视觉基线）",
                        "screenshot_path": _final_shot,
                    })
        except Exception:
            logger.debug("final screenshot skipped", exc_info=True)
    elif case_status != "passed" and not any(
        str(l.get("level") or "").lower() in ("error", "critical") for l in logs
    ):
        logs.append(summary_row)
    # 032 US2：console 证据（服务端本机 MCP；失败静默降级）
    try:
        from app.config import get_settings as _gs

        _s = _gs()
        if getattr(_s, "exec_console_evidence", True):
            from core.console_evidence import apply_console_evidence, collect_console_via_mcp

            _cap = int(getattr(_s, "exec_console_max_entries", 20) or 20)
            _entries = await collect_console_via_mcp(mcp_manager, _cap)
            logs = apply_console_evidence(logs, _entries, _cap)
    except Exception:
        logger.debug("console 证据采集跳过", exc_info=True)
    # B2：网络证据（问题请求摘要；默认开）——与 console 同一种"合并式归属"
    try:
        from app.config import get_settings as _gs_net

        _sn = _gs_net()
        if bool(getattr(_sn, "exec_network_evidence", True)):
            from core.run_evidence import apply_network_evidence, network_problem_lines

            _capn = int(getattr(_sn, "exec_network_max_entries", 10) or 10)
            _nr = await mcp_manager.call_tool("browser_network_requests", {"static": False})
            if isinstance(_nr, dict) and _nr.get("success", True):
                _lines = network_problem_lines(str(_nr.get("text") or ""), _capn)
                logs = apply_network_evidence(logs, _lines, _capn)
    except Exception:
        logger.debug("网络证据采集跳过", exc_info=True)
    # B2：视频证据收尾（章节 → 停止 → 落入 run 证据目录）
    if video_state.get("started"):
        try:
            from core.run_evidence import (
                apply_video_evidence,
                find_newest_video,
                parse_video_filename,
                stop_video_via_caller,
                web_path_for,
            )

            _chapter = ("失败：" + str(ota_result.get("error") or final_status)) if case_status != "passed" else "完成"
            try:
                await mcp_manager.call_tool("browser_video_chapter", {"title": _chapter[:80]})
            except Exception:
                pass
            _text = await stop_video_via_caller(lambda t, a: mcp_manager.call_tool(t, a))
            _fname = parse_video_filename(_text) or video_state.get("filename")
            _cwd = os.getcwd()
            _src = os.path.join(_cwd, _fname) if _fname else None
            if not (_src and os.path.isfile(_src)):
                _src = find_newest_video(_cwd, prefix="vt_run_")
            if _src and os.path.isfile(_src):
                os.makedirs(evidence_dir, exist_ok=True)
                _dest = os.path.join(evidence_dir, os.path.basename(_src))
                shutil.move(_src, _dest)
                logs = apply_video_evidence(logs, web_path_for(_dest))
        except Exception:
            logger.debug("视频证据收尾跳过", exc_info=True)
    try:
        saved_run_id = await save_run_results(
            case_id, case_status, start_time, end_time,
            (end_time - start_time).total_seconds(),
            None, None, logs,
            batch_id=batch_id,
            run_id=run_id,
        )
    except Exception:
        logger.exception("AgentRunner 写入 TestRun 失败 case_id=%s", case_id)
        saved_run_id = run_id

    # 跑成功 → 固化脚本（与客户端 AgentBridge 对齐：第二次起可秒级回放、零 LLM）
    if case_status == "passed" and tc is not None and not env_values:
        await _synthesize_and_persist_compiled_script(
            db=db, tc=tc, case_id=case_id, steps=steps,
            goal_text=goal_text, journal=list(getattr(runner, "journal", None) or []),
            llm_client=llm_client, model=model, base_url=base_url,
        )

    return {
        "case_id": case_id,
        "status": case_status,
        "agent_run_id": run.id,
        "run_id": saved_run_id,
        "batch_id": batch_id,
        "turns_used": ota_result.get("turns_used", 0),
        "result": ota_result.get("result"),
        "error": ota_result.get("error"),
    }


# ---------------------------------------------------------------------------
# 单用例入口
# ---------------------------------------------------------------------------


async def run_test_case(
    case_id: int,
    batch_id: int | None = None,
    environment_id: int | None = None,
    debug_mode: bool = False,
    run_id: int | None = None,
    backend: str | None = None,
    api_spec_patch: dict | None = None,
    owner_id: int | None = None,
):
    """Execute a UI test case via AgentRunner OTA + Playwright MCP.

    061：``owner_id`` 参与浏览器池键，同项目不同用户互不阻塞。

    ``backend`` 保留兼容参数，服务端 UI 路径一律走 OTA，忽略 legacy / browser_use。
    ``run_id`` 用于调试模式等已预创建 TestRun 的场景，保证 WS 广播 id 一致。
    """
    from core.browser_pool import BrowserPool

    project_id: int | None = None
    case_kind: str | None = None
    browser_type = 'chromium'
    headless = True
    base_url_override = None
    async with AsyncSessionLocal() as _db:
        try:
            tc = await crud.get_test_case(_db, case_id)
            if tc:
                project_id = tc.project_id
                case_kind = getattr(tc, "case_kind", None) or "functional"
        except SQLAlchemyError:
            logger.warning("Failed to load case %s for project lock", case_id, exc_info=True)
        if environment_id:
            try:
                # 093：走 crud.get_environment（便于单测 mock）并校验项目归属
                env = await crud.get_environment(_db, environment_id)
                if env is not None and project_id is not None:
                    _env_pid = getattr(env, "project_id", None)
                    if _env_pid is not None and int(_env_pid) != int(project_id):
                        logger.warning(
                            "拒绝跨项目环境访问 env_id=%s env.project_id=%s project_id=%s",
                            environment_id, _env_pid, project_id,
                        )
                        env = None
                if env:
                    browser_type = env.browser
                    headless = True  # 服务端始终用 headless 模式
                    base_url_override = env.base_url
            except SQLAlchemyError as exc:
                logger.warning("Environment lookup failed for env_id=%s: %s", environment_id, exc, exc_info=True)

    # ── API 用例分发：case_kind='api' 短路到接口执行器，不走浏览器 ──
    if case_kind == "api":
        return await _run_api_case_server_entry(
            case_id, batch_id, environment_id, run_id, spec_patch=api_spec_patch,
        )

    if project_id is not None:
        async with BrowserPool.project_lock(project_id, owner_id):
            return await _run_test_case_unlocked(
                case_id, batch_id, browser_type, headless, base_url_override,
                debug_mode=debug_mode, run_id=run_id, environment_id=environment_id,
            )
    return await _run_test_case_unlocked(
        case_id, batch_id, browser_type, headless, base_url_override,
        debug_mode=debug_mode, run_id=run_id, environment_id=environment_id,
    )


async def _run_api_case_server_entry(
    case_id: int,
    batch_id: int | None,
    environment_id: int | None,
    run_id: int | None,
    spec_patch: dict | None = None,
    client=None,
    session_reuse: bool = False,
) -> dict:
    """单用例 api 分发入口：自开 session 调 run_api_case_server。

    case_kind='api' 的用例不走浏览器/OTA，直接短路到接口执行器。
    ``spec_patch``：031（US9）执行侧参数（dataset_mode/loop_count/fail_policy）。
    """
    async with AsyncSessionLocal() as _db:
        return await run_api_case_server(
            case_id, db=_db, batch_id=batch_id, run_id=run_id,
            environment_id=environment_id, spec_patch=spec_patch,
            client=client, session_reuse=session_reuse,
            case_variables=None,
        )


async def _run_test_case_unlocked(
    case_id: int,
    batch_id: int | None,
    browser_type: str,
    headless: bool,
    base_url_override: str | None,
    *,
    debug_mode: bool = False,
    run_id: int | None = None,
    environment_id: int | None = None,
):
    # 097：Harness 固化用例直接走独立回放，不启动 AgentRunner / MCP / LLM
    try:
        async with AsyncSessionLocal() as _replay_db:
            _replay_case = await crud.get_test_case(_replay_db, case_id)
        if _replay_case is not None:
            from app.services.harness_solidify import validate_solidified_case

            _replay_spec = validate_solidified_case(_replay_case)
            if _replay_spec is not None:
                from core.agent_harness.replay import replay_case

                return await replay_case(
                    case_id,
                    _replay_case,
                    _replay_spec,
                    base_url=base_url_override,
                    environment_id=environment_id,
                    batch_id=batch_id,
                    run_id=run_id,
                )
    except Exception:  # noqa: BLE001 - 回放判断失败回退原执行链
        logger.warning("固化用例回放检查失败，回退 AgentRunner case_id=%s", case_id, exc_info=True)

    from core.playwright_manager import PlaywrightMCPManager

    mcp_manager = PlaywrightMCPManager(
        browser_type=browser_type,
        headless=headless,
    )
    start_time = tz_now()
    try:
        await mcp_manager.start()
    except Exception as exc:  # noqa: BLE001
        logger.exception("Failed to start MCP manager for case %s", case_id)
        await save_run_results(
            case_id, "failed", start_time, tz_now(),
            (tz_now() - start_time).total_seconds(),
            None, None,
            [{
                "step_id": None,
                "level": "CRITICAL",
                "message": f"Browser startup failed: {exc}",
                "screenshot_path": None,
            }],
            batch_id=batch_id,
            run_id=run_id,
        )
        try:
            await mcp_manager.stop()
        except (OSError, RuntimeError) as stop_exc:
            logger.info("MCP stop after start failure: %s", stop_exc, exc_info=True)
        return {"case_id": case_id, "status": "failed", "error": str(exc)}

    try:
        _agent_def = None
        try:
            from app.crud.agent_definition import get_active_by_type as _get_active
            async with AsyncSessionLocal() as _agent_db:
                _agent_def = await _get_active(_agent_db, "execution")
        except Exception:
            logger.warning("加载 execution AgentDefinition 失败", exc_info=True)

        if not await _should_use_agent_runner(_agent_def):
            return await _fail_ota_unavailable(
                case_id, _OTA_NOT_READY_MSG,
                batch_id=batch_id, run_id=run_id,
            )

        async with AsyncSessionLocal() as _agent_db:
            result = await run_test_case_via_agent(
                case_id, mcp_manager, _agent_db, _agent_def,
                base_url=base_url_override,
                batch_id=batch_id,
                run_id=run_id,
                environment_id=environment_id,
            )
        if result is None:
            return await _fail_ota_unavailable(
                case_id,
                "OTA AgentRunner 不可用（LLM 客户端创建失败或 Agent 未就绪）",
                batch_id=batch_id, run_id=run_id,
            )
        logger.info("AgentRunner 完成 case_id=%s status=%s", case_id, result.get("status", "N/A"))
        return result
    except Exception:  # noqa: BLE001
        logger.exception("Unhandled error in OTA run_test_case for case %s", case_id)
        return await _fail_ota_unavailable(
            case_id, "OTA 执行发生未处理异常",
            batch_id=batch_id, run_id=run_id,
        )
    finally:
        try:
            await mcp_manager.stop()
        except (OSError, RuntimeError):
            logger.warning("Failed to stop MCP manager", exc_info=True)


# ---------------------------------------------------------------------------
# 批量执行入口
# ---------------------------------------------------------------------------


async def run_batch_test_cases(
    case_ids: list[int],
    project_id: int,
    *,
    browser_pool=None,
    batch_id: int | None = None,
    environment_id: int | None = None,
    init_case_ids: list[int] | None = None,
    init_policy: str = "once",
    debug_mode: bool = False,
    triggered_by: str | None = None,
    api_spec_patch: dict | None = None,
    # 031（US10）：批次内复用同一 httpx.AsyncClient（cookie jar 共享）
    session_reuse: bool = False,
    # 033（US10）：用例间隔（毫秒）与首个失败即停止
    delay_ms: int = 0,
    stop_on_error: bool = False,
    # 039：UI 参数化覆盖（不写回用例）
    dataset_id: int | None = None,
    dataset_mode: str | None = None,
    loop_count: int | None = None,
    dataset_fail_fast: bool | None = None,
    # 039：仅失败重跑——按 (case_id, 组号) 过滤已展开的数据行
    dataset_group_filter: dict[int, list[int]] | None = None,
    # 051：纯 API 批次并发度（None=用配置；1 表示串行）
    api_concurrency: int | None = None,
    # 051：服务端 UI worker 数（None=用配置；1 表示串行）
    ui_workers: int | None = None,
    # 074：批次级网络模拟档位（仅 UI 用例生效）
    network_profile: dict | None = None,
    # 075：批次级登录态（storage_state）
    storage_state: dict | None = None,
    # 076：浏览器覆盖 / 移动设备仿真
    browser_override: str | None = None,
    device_profile: dict | None = None,
    # 061：执行用户；浏览器池/项目锁按 (project_id, owner_id) 隔离
    owner_id: int | None = None,
    # 069：测试数据池变量（仅 API 用例，运行时最高优先级）
    extra_variables: dict | None = None,
    # 069：服务虚拟化 URL 重写
    url_rewrites: list[dict] | None = None,
):
    """Execute multiple test cases sequentially in a single browser.

    Parameters
    ----------
    case_ids : list[int]
        IDs of test cases to execute.
    project_id : int
        Project owning the cases (used for browser pool lookup).
    browser_pool : BrowserPool class, optional
        Defaults to ``core.browser_pool.BrowserPool``.
    batch_id : int, optional
        RunBatch ID. If None, a new batch is created automatically.
    environment_id : int, optional
        Environment ID to use for browser settings and base URL.
    init_case_ids : list[int], optional
        IDs of initialization cases.
    init_policy : str
        ``once`` — run inits once at batch start；
        ``before_each`` — re-run inits before every main case.

    UI cases use AgentRunner OTA only. API cases use the API runner.
    Init-case failure aborts remaining cases. Browser cleanup happens in finally.
    """
    if browser_pool is None:
        from core.browser_pool import BrowserPool as browser_pool

    from core.browser_pool import BrowserPool
    from core.playwright_manager import PlaywrightMCPManager

    # 042：自动展开批次跳过已隔离用例（显式批跑 source 为空，不跳过）
    _quarantined_skipped = 0
    if batch_id is not None:
        try:
            async with AsyncSessionLocal() as _flaky_db:
                _batch_row = await crud.get_run_batch(_flaky_db, batch_id)
                _source = getattr(_batch_row, "source", None) if _batch_row else None
                from app.services.quality_flaky import filter_auto_cases
                _case_ids, _skipped = await filter_auto_cases(_flaky_db, case_ids, _source)
                if _skipped:
                    _quarantined_skipped = _skipped
                    case_ids = _case_ids
                    _batch_row.quarantined_count = _skipped
                    _batch_row.total_cases = max(0, int(getattr(_batch_row, "total_cases", 0) or 0) - _skipped)
                    if not case_ids:
                        from app.tz import now as _tz_now
                        _batch_row.total_cases = 0
                        _batch_row.status = "cancelled"
                        _batch_row.finished_at = _tz_now()
                    await _flaky_db.commit()
                    logger.info("批次 %s 跳过已隔离用例 %s 条", batch_id, _skipped)
        except Exception:
            logger.warning("Flaky 隔离过滤失败 batch=%s，按原用例继续", batch_id, exc_info=True)
    if not case_ids and _quarantined_skipped:
        return []

    # 039：在创建批次之前完成数据集预检/展开（避免孤儿批次）
    dataset_plan = None
    dataset_rows: dict[int, list[dict]] = {}
    dataset_group_numbers: dict[int, list[int]] = {}
    ui_env_values: dict = {}
    _plan_ids = list(dict.fromkeys([*(init_case_ids or []), *case_ids]))
    if _plan_ids:
        try:
            async with AsyncSessionLocal() as _plan_db:
                _plan_cases = []
                for _cid in _plan_ids:
                    _tc = await crud.get_test_case(_plan_db, _cid)
                    if _tc is not None:
                        _plan_cases.append(_tc)
                from app.services.dataset_execution import (
                    load_environment_values,
                    plan_batch_datasets,
                )

                _env_values, _env_errors = await load_environment_values(
                    _plan_db, environment_id, project_id=project_id
                )
                if _env_errors:
                    raise DatasetExecutionError(
                        [f"环境变量读取失败：{'、'.join(_env_errors[:5])}"]
                    )
                ui_env_values = _env_values
                dataset_plan = await plan_batch_datasets(
                    _plan_db,
                    _plan_cases,
                    dataset_id=dataset_id,
                    dataset_mode=dataset_mode,
                    loop_count=loop_count,
                    dataset_fail_fast=dataset_fail_fast,
                    env_values=_env_values,
                )
        except DatasetExecutionError:
            raise
        except Exception:
            logger.warning("数据集预检失败，按未绑定数据集执行", exc_info=True)
            dataset_plan = None
        if dataset_plan is not None and not dataset_plan.ok:
            raise DatasetExecutionError(dataset_plan.errors)
        if dataset_plan is not None:
            dataset_rows = {
                cid: rows for cid, rows in dataset_plan.rows_by_case.items() if rows
            }
            if dataset_group_filter:
                for _cid, _groups in dataset_group_filter.items():
                    _rows = dataset_rows.get(int(_cid))
                    if not _rows:
                        continue
                    _keep = {int(g) for g in (_groups or [])}
                    _kept_pairs = [
                        (idx, row) for idx, row in enumerate(_rows, start=1) if idx in _keep
                    ]
                    dataset_rows[int(_cid)] = [row for _, row in _kept_pairs]
                    dataset_group_numbers[int(_cid)] = [idx for idx, _ in _kept_pairs]
                dataset_rows = {cid: rows for cid, rows in dataset_rows.items() if rows}

    if dataset_rows:
        exec_queue = build_dataset_execution_queue(
            case_ids, init_case_ids, init_policy, dataset_rows, dataset_group_numbers
        )
        total_cases = len(exec_queue)
    else:
        exec_queue = build_batch_execution_queue(case_ids, init_case_ids, init_policy)
        total_cases = len(exec_queue)

    # 创建批次（如果未提供 batch_id）
    if batch_id is None:
        async with AsyncSessionLocal() as _db:
            batch = await crud.create_run_batch(_db, project_id, total_cases=total_cases, triggered_by=triggered_by)
            batch_id = batch.id

    mcp_manager = None
    base_url_override = None
    # 031（US10）：复用会话 → 批次共享一个 httpx.AsyncClient（cookie jar 自然共享）
    _shared_client = None
    if session_reuse:
        try:
            import httpx as _httpx

            _shared_client = _httpx.AsyncClient()
            logger.info("复用会话模式已开启：批次内共享 HTTP 客户端（cookie 共享）batch_id=%s", batch_id)
        except Exception:  # noqa: BLE001 - 建 client 失败不应阻断批次
            logger.warning("创建共享 HTTP 客户端失败，退回每用例独立 client", exc_info=True)
            _shared_client = None

    import asyncio
    from app import execution_control
    _cur = asyncio.current_task()
    if _cur is not None and batch_id is not None:
        await execution_control.register_batch_task(batch_id, _cur)

    # 051：纯 API 批次不占用浏览器项目锁（UI 批次仍串行化同项目浏览器）
    _all_api_hint = False
    if case_ids and not init_case_ids:
        try:
            async with AsyncSessionLocal() as _kind_db:
                _kinds_hint: dict[int, str] = {}
                for _cid in dict.fromkeys(case_ids):
                    _tc = await crud.get_test_case(_kind_db, _cid)
                    _kinds_hint[_cid] = (
                        getattr(_tc, "case_kind", None) or "functional"
                        if _tc is not None else "functional"
                    )
                _all_api_hint = all(v == "api" for v in _kinds_hint.values()) and bool(_kinds_hint)
        except Exception:  # noqa: BLE001 - 判定失败退化为串行+加锁
            logger.warning("批次类型预判失败，退回串行路径", exc_info=True)

    import contextlib

    _lock_cm = (
        contextlib.nullcontext()
        if _all_api_hint
        else BrowserPool.project_lock(project_id, owner_id)
    )
    try:
        async with _lock_cm, AsyncSessionLocal() as batch_db:
            # ── AgentRunner OTA 就绪检查 ────────────────────────────────────
            agent_def = None
            use_agent_runner = False
            agent_llm_client = None
            agent_init_error: str | None = None
            # 051：纯 API 批次不需要 OTA/LLM，跳过初始化（否则会在建 client 处阻塞）
            if not _all_api_hint:
                try:
                    from app.crud.agent_definition import get_active_by_type
                    agent_def = await get_active_by_type(batch_db, "execution")
                    if await _should_use_agent_runner(agent_def):
                        agent_llm_client = await create_openai_client(agent_type="execution")
                        use_agent_runner = True
                        logger.info(
                            "AgentRunner 模式已激活: agent_def_id=%s, name=%s",
                            agent_def.id, agent_def.name,
                        )
                    else:
                        agent_init_error = _OTA_NOT_READY_MSG
                except Exception as exc:
                    agent_init_error = f"OTA AgentRunner 初始化失败: {exc}"
                    logger.warning("%s", agent_init_error, exc_info=True)

            # Get project/environment browser settings
            try:
                if environment_id:
                    env = await crud.get_environment(batch_db, environment_id)
                    if env:
                        browser_type = env.browser
                        headless = True  # 服务端始终用 headless 模式
                        base_url_override = env.base_url
                    else:
                        project_data = await crud.get_project(batch_db, project_id)
                        browser_type = project_data.browser if project_data and project_data.browser else 'chromium'
                        headless = True  # 服务端始终用 headless 模式
                else:
                    project_data = await crud.get_project(batch_db, project_id)
                    browser_type = project_data.browser if project_data and project_data.browser else 'chromium'
                    headless = True  # 服务端始终用 headless 模式
            except SQLAlchemyError:
                logger.warning("Failed to load environment/project settings; falling back to defaults", exc_info=True)
                browser_type = 'chromium'
                headless = True
            if browser_override:
                browser_type = browser_override

            # 先预创建所有 pending TestRun 记录（在浏览器启动之前），
            # 确保即使浏览器启动失败，报告页面也能看到用例执行记录
            if dataset_rows:
                precreated_runs = await precreate_dataset_runs(
                    batch_db, case_ids, batch_id,
                    init_case_ids=init_case_ids, init_policy=init_policy,
                    dataset_rows=dataset_rows,
                    dataset_group_numbers=dataset_group_numbers,
                )
            else:
                precreated_runs = [
                    (cid, rid, is_init, None, None)
                    for cid, rid, is_init in await precreate_pending_runs(
                        batch_db, case_ids, batch_id,
                        init_case_ids=init_case_ids, init_policy=init_policy,
                    )
                ]

            # ── API 用例分发：加载 case_kind 映射 ──────────────────
            # case_kind='api' 的用例短路到 run_api_case_server，不走浏览器；
            # 全部为 api 时跳过浏览器创建（避免无浏览器环境启动失败）。
            case_kinds: dict[int, str] = {}
            try:
                for _cid, _rid, _is_init, _group, _row in precreated_runs:
                    _tc = await crud.get_test_case(batch_db, _cid)
                    case_kinds[_cid] = (
                        getattr(_tc, "case_kind", None) or "functional"
                        if _tc is not None else "functional"
                    )
            except Exception:  # noqa: BLE001 - 映射加载失败回退浏览器路径
                logger.warning("加载 case_kind 映射失败，api 用例将走浏览器路径", exc_info=True)
            all_api = bool(precreated_runs) and all(
                case_kinds.get(cid, "functional") == "api"
                for cid, *_ in precreated_runs
            )
            has_ui = any(
                case_kinds.get(cid, "functional") != "api"
                for cid, *_ in precreated_runs
            )

            async def _abort_remaining_from(start_idx: int, message: str) -> None:
                for j in range(start_idx, len(precreated_runs)):
                    _, rid, *_ = precreated_runs[j]
                    await mark_run_failed(batch_db, rid, message, batch_id=batch_id)

            async def _skip_groups_after(case_id: int, start_idx: int, message: str) -> None:
                for j in range(start_idx, len(precreated_runs)):
                    cid2, rid2, _init2, group2, _row2 = precreated_runs[j]
                    if cid2 == case_id and group2 is not None:
                        await mark_run_skipped(batch_db, rid2, message, batch_id=batch_id)

            # 051：纯 API 批次并发执行（顺序与预创建记录一致，每例独立 session）
            _conc = api_concurrency
            if _conc is None:
                try:
                    from app.config import get_settings as _get_settings_051
                    _conc = int(getattr(_get_settings_051(), "batch_api_concurrency", 4) or 4)
                except Exception:  # noqa: BLE001
                    _conc = 4
            _conc = max(1, min(32, int(_conc)))
            if (
                all_api
                and _conc > 1
                and len(precreated_runs) > 1
                and not init_case_ids
                and not dataset_rows
            ):
                from core.runner._parallel import run_api_batch_parallel

                results = await run_api_batch_parallel(
                    precreated_runs,
                    batch_id=batch_id,
                    concurrency=_conc,
                    environment_id=environment_id,
                    api_spec_patch=api_spec_patch,
                    shared_client=_shared_client,
                    session_reuse=session_reuse,
                    stop_on_error=stop_on_error,
                    project_id=project_id,
                    extra_variables=extra_variables,
                    url_rewrites=url_rewrites,
                )
                return results

            # 055：混合批次先并发跑 API 子集，再按 UI 路径跑其余用例
            if (
                has_ui
                and _conc > 1
                and not init_case_ids
                and not dataset_rows
                and sum(1 for cid, *_ in precreated_runs if case_kinds.get(cid) == "api") > 1
            ):
                _api_runs = [r for r in precreated_runs if case_kinds.get(r[0]) == "api"]
                _ui_runs = [r for r in precreated_runs if case_kinds.get(r[0]) != "api"]
                if _api_runs and _ui_runs:
                    from core.runner._parallel import run_api_batch_parallel
                    api_results = await run_api_batch_parallel(
                        _api_runs,
                        batch_id=batch_id,
                        concurrency=_conc,
                        environment_id=environment_id,
                        api_spec_patch=api_spec_patch,
                        shared_client=_shared_client,
                        session_reuse=session_reuse,
                        stop_on_error=stop_on_error,
                        project_id=project_id,
                        extra_variables=extra_variables,
                        url_rewrites=url_rewrites,
                    )
                    precreated_runs = _ui_runs
                    from app.services.control_store import is_stopped_any

                    if await is_stopped_any(batch_id):
                        for _, _rid, *_ in precreated_runs:
                            await mark_run_failed(batch_db, _rid, "批次已停止", batch_id=batch_id)
                        return api_results
                    logger.info(
                        "055 混合批次：API %d 条已并发完成，继续 UI %d 条",
                        len(_api_runs), len(_ui_runs),
                    )

            # UI 用例需要 OTA；未就绪则明确失败，不回退 legacy
            # UI 用例需要 OTA；未就绪则明确失败，不回退 legacy
            if has_ui and not use_agent_runner:
                fail_msg = agent_init_error or _OTA_NOT_READY_MSG
                results = []
                for case_id, _rid, is_init, _group, _row in precreated_runs:
                    if case_kinds.get(case_id) == "api":
                        result = await run_api_case_server(
                            case_id, db=batch_db, batch_id=batch_id, run_id=_rid,
                            environment_id=environment_id,
                            # 031（US9）：执行侧数据驱动参数（dataset_mode/loop_count/fail_policy）
                            spec_patch=api_spec_patch,
                            # 031（US10）：复用会话（共享 client）
                            client=_shared_client,
                            session_reuse=session_reuse,
                            case_variables=extra_variables,
                            url_rewrites=url_rewrites,
                        )
                    else:
                        await _record_batch_case_failure(
                            batch_db, _rid, batch_id, message=fail_msg,
                        )
                        result = {
                            "case_id": case_id,
                            "status": "failed",
                            "error": fail_msg,
                            "batch_id": batch_id,
                        }
                    results.append(result)
                return results

            # 创建或复用浏览器（全部为 api 用例时跳过，无需浏览器）
            if all_api:
                mcp_manager = None
            else:
                try:
                    async def _factory():
                        mgr = PlaywrightMCPManager(browser_type=browser_type, headless=headless)
                        await mgr.start()
                        return mgr

                    existing = await browser_pool.get_or_create(
                        project_id, _factory, owner_id=owner_id
                    )
                    if existing is not None:
                        mcp_manager = existing
                    else:
                        mcp_manager = await _factory()
                        await browser_pool.register(
                            project_id, mcp_manager, owner_id=owner_id
                        )
                except Exception as exc:  # noqa: BLE001 - 见下方注释
                    # Broad catch is necessary: PlaywrightMCPManager.start spawns an npx
                    # subprocess, opens stdio pipes, and talks to a Playwright MCP server.
                    # Failures can surface as OSError (subprocess), ConnectionError, or
                    # asyncio.TimeoutError — any of them must be reported as a clean
                    # "browser startup failed" so all pre-created pending TestRun
                    # records get marked as failed consistently.
                    logger.exception("Failed to start browser for batch %s", batch_id)
                    for _cid, _rid, _is_init, _group, _row in precreated_runs:
                        await _record_batch_case_failure(
                            batch_db, _rid, batch_id,
                            message=f"Browser startup failed: {exc}",
                        )
                    return

                # Clear cookies once at batch start
                await mcp_manager.clear_cookies()

            # 051 Phase 4：服务端 UI 多 worker 并行（仅无 init/数据集的简单批次）。
            # 每个 worker 独立浏览器；任一 worker 创建失败则回退串行，避免半途混跑。
            _ui_workers = ui_workers
            if _ui_workers is None:
                try:
                    from app.config import get_settings as _get_settings_051_ui
                    _ui_workers = int(getattr(_get_settings_051_ui(), "ui_workers", 1) or 1)
                except Exception:  # noqa: BLE001
                    _ui_workers = 1
            _ui_workers = max(1, min(8, int(_ui_workers)))
            try:
                _settings_ui = _get_settings_051_ui()
                _ui_workers = min(_ui_workers, int(getattr(_settings_ui, "ui_workers_max", 4) or 4))
            except Exception:  # noqa: BLE001 - 配置读取失败保留请求值
                pass
            if (
                has_ui
                and use_agent_runner
                and mcp_manager is not None
                and _ui_workers > 1
                and len(precreated_runs) > 1
                and not init_case_ids
                and not dataset_rows
                and not debug_mode
            ):
                _extra_managers: list = []
                try:
                    for _slot in range(1, min(_ui_workers, len(precreated_runs))):
                        _mgr = PlaywrightMCPManager(
                            browser_type=browser_type, headless=headless
                        )
                        await _mgr.start()
                        _extra_managers.append(_mgr)
                except Exception:  # noqa: BLE001 - 创建失败回退串行
                    logger.warning(
                        "UI worker 浏览器创建失败，回退串行 batch=%s", batch_id,
                        exc_info=True,
                    )
                    for _mgr in _extra_managers:
                        try:
                            await _mgr.stop()
                        except Exception:  # noqa: BLE001
                            pass
                    _extra_managers = []

                if _extra_managers:
                    from core.runner._parallel import run_ui_batch_parallel

                    _ui_managers = [mcp_manager, *_extra_managers]

                    async def _execute_ui(entry, case_db, mgr):
                        _cid, _rid, _is_init, _group, _row = entry
                        return await run_test_case_via_agent(
                            _cid, mgr, case_db, agent_def,
                            llm_client=agent_llm_client,
                            base_url=base_url_override,
                            batch_id=batch_id,
                            run_id=_rid,
                            dataset_group=_group,
                            dataset_row=_row,
                            env_values=ui_env_values,
                            environment_id=environment_id,
                            network_profile=network_profile,
                            storage_state=storage_state,
                            device_profile=device_profile,
                        )

                    try:
                        return await run_ui_batch_parallel(
                            precreated_runs,
                            batch_id=batch_id,
                            workers=len(_ui_managers),
                            managers=_ui_managers,
                            execute=_execute_ui,
                            mark_failed=mark_run_failed,
                            stop_on_error=stop_on_error,
                            delay_ms=delay_ms,
                        )
                    finally:
                        for _mgr in _extra_managers:
                            try:
                                await _mgr.stop()
                            except Exception:  # noqa: BLE001
                                logger.debug("关闭 UI worker 浏览器失败", exc_info=True)

            results = []
            _skip_case_groups: set[int] = set()
            for idx, (case_id, _rid, is_init, _group, _row) in enumerate(precreated_runs):
                from app import execution_control
                if _group is not None and case_id in _skip_case_groups:
                    continue
                await execution_control.wait_if_paused(batch_id)
                if batch_id:
                    # 062：跨 worker 暂停标记（暂停请求可能落在别的进程）
                    from app.database import AsyncSessionLocal as _CtlSession
                    from app.services.control_store import is_pause_requested as _db_paused

                    while True:
                        try:
                            async with _CtlSession() as _ctl_db:
                                _paused = await _db_paused(_ctl_db, batch_id)
                        except Exception:  # noqa: BLE001 - 控制表不可用时退回内存
                            _paused = False
                        if not _paused or execution_control.is_stopped(batch_id):
                            break
                        await execution_control.wait_if_paused(batch_id)
                        import asyncio as _asyncio_pause

                        await _asyncio_pause.sleep(1)
                _stopped = execution_control.is_stopped(batch_id)
                if not _stopped and batch_id:
                    try:
                        from app.services.control_store import is_stop_requested as _db_stopped
                        _stopped = await _db_stopped(batch_db, batch_id)
                    except Exception:  # noqa: BLE001 - 控制表不可用时退回内存标记
                        _stopped = False
                if _stopped:
                    await crud.cancel_remaining_batch_runs(
                        batch_db, batch_id, message="用户停止执行",
                    )
                    await batch_db.commit()
                    break
                # 033（US10）：用例间隔（首例前不等待；不影响暂停/停止检查）
                if delay_ms and idx > 0:
                    import asyncio as _asyncio_delay

                    await _asyncio_delay.sleep(delay_ms / 1000)
                try:
                    if case_kinds.get(case_id) == "api":
                        result = await run_api_case_server(
                            case_id, db=batch_db, batch_id=batch_id, run_id=_rid,
                            environment_id=environment_id,
                            # 031（US9）：执行侧数据驱动参数
                            spec_patch=api_spec_patch,
                            # 031（US10）：复用会话（共享 client）
                            client=_shared_client,
                            session_reuse=session_reuse,
                            case_variables=extra_variables,
                            url_rewrites=url_rewrites,
                        )
                    else:
                        # 039：每个数据组从干净会话开始（避免上一组登录态串组）
                        if _group is not None and mcp_manager is not None:
                            try:
                                await mcp_manager.clear_cookies()
                            except Exception:  # noqa: BLE001 - 清理失败不应中断组执行
                                logger.warning("清 cookie 失败（组隔离）case=%s", case_id, exc_info=True)
                        result = await run_test_case_via_agent(
                            case_id, mcp_manager, batch_db, agent_def,
                            llm_client=agent_llm_client,
                            base_url=base_url_override,
                            batch_id=batch_id,
                            run_id=_rid,
                            dataset_group=_group,
                            dataset_row=_row,
                            env_values=ui_env_values,
                            environment_id=environment_id,
                            network_profile=network_profile,
                            storage_state=storage_state,
                            device_profile=device_profile,
                        )
                        if result is None:
                            fail_msg = "OTA AgentRunner 不可用（执行中返回 None）"
                            await _record_batch_case_failure(
                                batch_db, _rid, batch_id, message=fail_msg,
                            )
                            result = {
                                "case_id": case_id,
                                "status": "failed",
                                "error": fail_msg,
                                "batch_id": batch_id,
                            }
                    results.append(result)
                    status = result.get("status") if isinstance(result, dict) else None
                    logger.info(
                        "Batch case %s finished: %s (init=%s policy=%s)",
                        case_id, status, is_init, init_policy,
                    )
                    if is_init and status == "failed":
                        logger.warning(
                            "Init case %s failed — abort remaining in batch %s",
                            case_id, batch_id,
                        )
                        await _abort_remaining_from(
                            idx + 1, f"因初始化用例 {case_id} 失败而跳过",
                        )
                        break
                    # 039：组间失败策略（只跳过同一用例的后续数据组）
                    if (
                        status == "failed"
                        and _group is not None
                        and dataset_plan is not None
                        and dataset_plan.fail_fast.get(case_id)
                    ):
                        await _skip_groups_after(
                            case_id, idx + 1, "前序数据组失败（fail_fast）"
                        )
                        _skip_case_groups.add(case_id)
                    # 033（US10）：首个失败即停止（剩余标记跳过）
                    if stop_on_error and not is_init and status == "failed":
                        logger.info(
                            "stop_on_error: case %s failed — aborting remaining batch %s",
                            case_id, batch_id,
                        )
                        await _abort_remaining_from(
                            idx + 1, "因前序用例失败而停止（stop_on_error）",
                        )
                        break
                except Exception as exc:  # noqa: BLE001 - 见下方注释
                    # Broad catch: OTA / API / DB 任一未处理异常都要落到预创建 TestRun
                    label = "init-case" if is_init else "case"
                    logger.exception("Batch %s %s failed with exception", label, case_id)
                    try:
                        await batch_db.rollback()  # 会话可能已被中途落库失败污染
                    except Exception:
                        logger.debug("rollback before failure record failed", exc_info=True)
                    await _record_batch_case_failure(
                        batch_db, _rid, batch_id,
                        message=f"Batch {label} executor exception: {exc}",
                    )
                    results.append({
                        "case_id": case_id,
                        "status": "failed",
                        "error": str(exc),
                        "batch_id": batch_id,
                    })
                    # 执行链审计：异常路径同样要遵守数据组 fail_fast 与 stop_on_error
                    if (
                        _group is not None
                        and dataset_plan is not None
                        and dataset_plan.fail_fast.get(case_id)
                    ):
                        await _skip_groups_after(
                            case_id, idx + 1, "前序数据组失败（fail_fast）"
                        )
                        _skip_case_groups.add(case_id)
                    if stop_on_error and not is_init:
                        logger.info(
                            "stop_on_error: case %s exception — aborting remaining batch %s",
                            case_id, batch_id,
                        )
                        await _abort_remaining_from(
                            idx + 1, "因前序用例失败而停止（stop_on_error）",
                        )
                        break
                    if is_init:
                        await _abort_remaining_from(
                            idx + 1, f"因初始化用例 {case_id} 失败而跳过",
                        )
                        break

            return results
    finally:
        if _shared_client is not None:
            try:
                await _shared_client.aclose()
            except Exception:  # noqa: BLE001 - 关闭失败不影响批次结果
                logger.debug("关闭共享 HTTP 客户端失败", exc_info=True)
            _shared_client = None
        if batch_id is not None:
            try:
                from app.services.quality_flaky import on_batch_finished
                async with AsyncSessionLocal() as _quality_db:
                    await on_batch_finished(_quality_db, batch_id)
            except Exception:
                logger.warning("Flaky 恢复回调失败 batch=%s", batch_id, exc_info=True)
            await execution_control.clear_batch(batch_id)
