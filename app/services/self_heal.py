"""052：失败自愈闭环（定位器失效 → 清理学习定位器 → 单次受控重跑）。

只处理 ``failure_kind=locator`` 且失败步骤确实存有学习/自愈定位器的用例；
断言、鉴权、环境、数据、脚本类失败只返回建议，不改数据、不重跑。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from app.config import get_settings
from app.services.batch_rerun import create_rerun_batch
from app.services.failure_triage import classify_run, load_report_steps

logger = logging.getLogger(__name__)

_SUGGESTIONS: dict[str, str] = {
    "locator": "定位器可能已失效：有学习定位器时清理后重跑一次，让执行引擎重新学习。",
    "assertion": "核对断言期望值与实际结果；若页面/接口已变更，请更新用例断言。",
    "env": "检查被测服务与网络连通性；环境类失败会由 049 自动重试一次。",
    "auth": "登录态或令牌失效：更新环境中的账号/令牌后重跑。",
    "data": "测试数据缺失或状态不符：准备数据后重跑。",
    "script": "脚本步骤或变量出错：检查自定义脚本与变量引用。",
    "unknown": "查看报告步骤与执行日志后手动修复。",
}


def _step_order(step: dict[str, Any]) -> int:
    try:
        return int(step.get("step_order") or step.get("order") or 0)
    except (TypeError, ValueError):
        return 0


def _failed_steps(steps: list[Any]) -> list[dict[str, Any]]:
    out = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        if step.get("success") is False or str(step.get("status") or "") in ("failed", "error"):
            out.append(step)
    return out


async def _locator_candidates(db, run) -> list[dict[str, Any]]:
    """返回失败步骤中仍存有学习/自愈定位器的步骤。"""
    from app import db_models

    steps = load_report_steps(getattr(run, "report_path", None))
    failed = _failed_steps(steps or [])
    if not failed or not getattr(run, "case_id", None):
        return []
    candidates: list[dict[str, Any]] = []
    for step in failed:
        order = _step_order(step)
        stmt = select(db_models.TestStep).where(db_models.TestStep.case_id == run.case_id)
        if order:
            stmt = stmt.where(db_models.TestStep.step_order == order)
        else:
            desc = str(step.get("description") or step.get("name") or "").strip()
            if not desc:
                continue
            stmt = stmt.where(db_models.TestStep.description == desc)
        row = (await db.execute(stmt.limit(1))).scalars().first()
        if row is None:
            continue
        if row.learned_locator or row.healed_selector:
            candidates.append(
                {
                    "step_id": row.id,
                    "step_order": row.step_order,
                    "description": row.description,
                    "learned": bool(row.learned_locator),
                    "healed": bool(row.healed_selector),
                }
            )
    return candidates


async def analyze_run(db, run) -> dict[str, Any]:
    """只读分析：返回类别、建议与是否可自动自愈。"""
    kind = getattr(run, "failure_kind", None)
    if not kind:
        classified = classify_run(
            status=getattr(run, "status", ""),
            report_path=getattr(run, "report_path", None),
        )
        kind = classified[0] if classified else "unknown"
    candidates = []
    if kind == "locator":
        candidates = await _locator_candidates(db, run)
    can = bool(kind == "locator" and candidates)
    return {
        "run_id": getattr(run, "id", None),
        "case_id": getattr(run, "case_id", None),
        "failure_kind": kind,
        "can_auto_heal": can,
        "suggestion": _SUGGESTIONS.get(kind, _SUGGESTIONS["unknown"]),
        "candidates": candidates,
        "cleared": 0,
        "retry_batch_id": None,
        "actions": ["rerun"] if can else [],
    }


async def _clear_locators(db, candidates: list[dict[str, Any]]) -> int:
    from app import db_models

    cleared = 0
    for item in candidates:
        row = await db.get(db_models.TestStep, item["step_id"])
        if row is None or not (row.learned_locator or row.healed_selector):
            continue
        row.learned_locator = None
        row.healed_selector = None
        cleared += 1
    return cleared


async def _create_self_heal_batch(
    db,
    batch,
    case_ids: set[int],
    *,
    user_id: int | None,
    triggered_by: str | None,
    environment_id: int | None = None,
    auto_retry: bool = True,
) -> int | None:
    settings = get_settings()
    info = await create_rerun_batch(
        db,
        batch,
        kinds={"locator"},
        only_case_ids=case_ids,
        max_cases=settings.self_heal_max_cases,
        name_suffix="定位自愈重跑",
        auto_retry=auto_retry,
        triggered_by=triggered_by,
        user_id=user_id,
        environment_id=environment_id,
    )
    new_batch = info.get("batch")
    return int(new_batch.id) if new_batch is not None else None


async def _create_self_heal_batch_safe(
    db,
    batch,
    case_ids: set[int],
    *,
    candidates: list[dict[str, Any]] | None = None,
    user_id: int | None,
    triggered_by: str | None,
    environment_id: int | None = None,
) -> int | None:
    """093：建自愈子批次；若同父批次已存在自动重试子批次（环境重试先建），
    则自愈批次以非 auto_retry 子批次创建，避免撞 ux_run_batches_auto_retry_parent。
    """
    from sqlalchemy.exc import IntegrityError

    from app.services.failure_retry import _find_existing_retry

    existing_auto = await _find_existing_retry(db, batch.id)
    try:
        return await _create_self_heal_batch(
            db, batch, case_ids, user_id=user_id, triggered_by=triggered_by,
            environment_id=environment_id, auto_retry=existing_auto is None,
        )
    except IntegrityError:
        # 并发收尾：另一个协程已建 auto_retry 子批次 → 回滚（同时撤回清定位器）后重试非 auto 子批次
        await db.rollback()
        logger.warning("批次 %s 自愈子批次撞唯一索引，改为非自动重试子批次", batch.id)
        if candidates:
            # 回滚撤回了清定位器，重试前重新清理（随后创建子批次时提交）
            await _clear_locators(db, candidates)
        return await _create_self_heal_batch(
            db, batch, case_ids, user_id=user_id, triggered_by=triggered_by,
            environment_id=environment_id, auto_retry=False,
        )


async def trigger_self_heal(
    db,
    run,
    *,
    user_id: int | None = None,
    triggered_by: str | None = None,
    environment_id: int | None = None,
) -> dict[str, Any]:
    """手动自愈：清理该用例失败步骤的学习定位器并创建一次重跑批次。"""
    from app import db_models

    payload = await analyze_run(db, run)
    if not payload["can_auto_heal"]:
        return payload
    batch = await db.get(db_models.RunBatch, getattr(run, "batch_id", None))
    if batch is None:
        return payload
    # 093：清定位器与创建子批次在同一事务事务内完成；失败回滚不丢学习定位器
    cleared = await _clear_locators(db, payload["candidates"])
    retry_id = None
    if cleared:
        retry_id = await _create_self_heal_batch_safe(
            db,
            batch,
            {int(run.case_id)},
            candidates=payload["candidates"],
            user_id=user_id,
            triggered_by=triggered_by,
            environment_id=environment_id,
        )
        if retry_id is None:
            await db.commit()
    payload["cleared"] = cleared if retry_id is not None else 0
    payload["retry_batch_id"] = retry_id
    return payload


async def maybe_self_heal(
    batch_id: int,
    *,
    summary: dict[str, Any] | None = None,
    user_id: int | None = None,
) -> dict[str, Any] | None:
    """批次收尾自动自愈：仅原始批次、locator 失败且有学习定位器时触发一次。"""
    from app import db_models
    from app.database import AsyncSessionLocal

    settings = get_settings()
    if not settings.self_heal_enabled:
        return None
    async with AsyncSessionLocal() as db:
        batch = await db.get(db_models.RunBatch, batch_id)
        if batch is None:
            return None
        if batch.parent_batch_id is not None or bool(batch.auto_retry):
            return None
        runs = (
            await db.execute(
                select(db_models.TestRun).where(
                    db_models.TestRun.batch_id == batch_id,
                    db_models.TestRun.status == "failed",
                    db_models.TestRun.failure_kind == "locator",
                )
            )
        ).scalars().all()
        all_candidates: list[dict[str, Any]] = []
        case_ids: set[int] = set()
        for run in runs:
            items = await _locator_candidates(db, run)
            if not items:
                continue
            all_candidates.extend(items)
            case_ids.add(int(run.case_id))
        if not all_candidates:
            return None
        # 093：先清后建在同一事务内；撞唯一索引时回滚重试非 auto 子批次，保证定位器不丢
        cleared = await _clear_locators(db, all_candidates)
        if not cleared:
            return None
        retry_id = await _create_self_heal_batch_safe(
            db,
            batch,
            case_ids,
            candidates=all_candidates,
            user_id=user_id,
            triggered_by="self-heal",
        )
        if retry_id is None:
            await db.commit()
        info = {
            "locators_cleared": cleared,
            "cases": len(case_ids),
            "candidates": all_candidates,
            "retry_batch_id": retry_id,
        }
        if summary is not None:
            summary["self_heal"] = info
            batch.failure_summary = summary
            await db.commit()
        return info


__all__ = ["analyze_run", "trigger_self_heal", "maybe_self_heal"]
