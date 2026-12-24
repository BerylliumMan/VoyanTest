# app/crud/testcase.py - 测试步骤 + 测试用例 CRUD
import logging

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app import db_models, models

logger = logging.getLogger(__name__)


# ----------------------------
# 测试步骤CRUD
# ----------------------------

async def create_test_step(db: AsyncSession, step: models.TestStepCreate) -> db_models.TestStep:
    """创建测试步骤（不 commit，由调用者负责）"""
    db_step = db_models.TestStep(
        case_id=step.case_id,
        step_order=step.step_order,
        description=step.description,
        parsed_result=step.parsed_result
    )
    db.add(db_step)
    await db.flush()
    await db.refresh(db_step)
    return db_step

async def get_steps_for_case(db: AsyncSession, case_id: int) -> list[db_models.TestStep]:
    """获取测试用例的所有步骤"""
    result = await db.execute(
        select(db_models.TestStep)
        .where(db_models.TestStep.case_id == case_id)
        .order_by(db_models.TestStep.step_order.asc())
    )
    return result.scalars().all()

async def delete_steps_for_case(db: AsyncSession, case_id: int) -> None:
    """删除测试用例的所有步骤（不 commit，由调用者负责）"""
    # 先将 RunLog 中对这些步骤的引用置空，否则 FK 约束会阻止删除
    subq = select(db_models.TestStep.id).where(db_models.TestStep.case_id == case_id)
    await db.execute(
        update(db_models.RunLog)
        .where(db_models.RunLog.step_id.in_(subq))
        .values(step_id=None)
    )
    await db.execute(delete(db_models.TestStep).where(db_models.TestStep.case_id == case_id))

# ----------------------------
# 测试用例CRUD
# ----------------------------

async def get_next_project_case_number(db: AsyncSession, project_id: int) -> int:
    """获取项目内下一个用例编号"""
    result = await db.execute(
        select(db_models.TestCase.project_case_number)
        .where(db_models.TestCase.project_id == project_id)
        .order_by(db_models.TestCase.project_case_number.desc())
    )
    max_num = result.scalar()
    return (max_num + 1) if max_num else 1


async def create_test_case(db: AsyncSession, case: models.TestCaseCreate) -> db_models.TestCase:
    """创建测试用例及其步骤（单事务）"""
    kind = getattr(case, "case_kind", None) or "functional"
    if kind not in ("functional", "ui", "api"):
        kind = "ui"
    db_case = db_models.TestCase(
        project_id=case.project_id,
        module_id=case.module_id,
        project_case_number=await get_next_project_case_number(db, case.project_id),
        name=case.name,
        description=case.description,
        case_kind=kind,
        is_init=bool(getattr(case, "is_init", False)),
        tags=getattr(case, "tags", None),
        priority=getattr(case, "priority", None) or "medium",
        # 接口用例（case_kind='api'）的请求快照；UI/功能用例恒为 None
        api_spec=getattr(case, "api_spec", None),
        api_definition_id=getattr(case, "api_definition_id", None),
        definition_version=getattr(case, "definition_version", None),
        # 039：参数声明与数据集绑定
        parameters=getattr(case, "parameters", None),
        dataset_id=getattr(case, "dataset_id", None),
        dataset_mode=getattr(case, "dataset_mode", None) or "sequential",
        loop_count=getattr(case, "loop_count", None) or 1,
        fail_fast=bool(getattr(case, "fail_fast", False)),
    )
    db.add(db_case)
    await db.flush()

    # 创建步骤
    created_steps = []
    for step_data in case.steps:
        db_step = db_models.TestStep(
            case_id=db_case.id,
            step_order=step_data.step_order,
            description=step_data.description,
            parsed_result=step_data.parsed_result,
            retry_max=int(getattr(step_data, "retry_max", 0) or 0),
            retry_delay=float(getattr(step_data, "retry_delay", 1.0) or 0.0),
            assertions=list(getattr(step_data, "assertions", None) or []),
            structured_step=getattr(step_data, "structured_step", None),
            learned_locator=getattr(step_data, "learned_locator", None),
            cacheable=bool(getattr(step_data, "cacheable", True)),
        )
        db.add(db_step)
        created_steps.append(db_step)

    await db.commit()
    await db.refresh(db_case)
    db_case.steps = created_steps
    return db_case


def _case_kind_filter(case_kind: str | None):
    if case_kind in ("functional", "ui", "api"):
        return [db_models.TestCase.case_kind == case_kind]
    return []


async def get_test_case(db: AsyncSession, case_id: int) -> db_models.TestCase | None:
    """通过ID获取测试用例"""
    result = await db.execute(
        select(db_models.TestCase)
        .options(selectinload(db_models.TestCase.steps))
        .where(db_models.TestCase.id == case_id)
    )
    return result.scalar_one_or_none()

async def get_all_test_cases_for_project(
    db: AsyncSession, project_id: int, case_kind: str | None = None,
) -> list[db_models.TestCase]:
    """获取项目的所有测试用例"""
    conditions = [db_models.TestCase.project_id == project_id, *_case_kind_filter(case_kind)]
    result = await db.execute(
        select(db_models.TestCase)
        .options(selectinload(db_models.TestCase.steps), selectinload(db_models.TestCase.module))
        .where(*conditions)
        .order_by(db_models.TestCase.project_case_number.asc())
    )
    return result.scalars().all()

async def get_all_test_cases_for_project_paginated(
    db: AsyncSession, project_id: int, page: int = 1, size: int = 20,
    case_kind: str | None = None,
) -> dict[str, any]:
    """分页获取项目的测试用例"""
    conditions = [db_models.TestCase.project_id == project_id, *_case_kind_filter(case_kind)]
    count_result = await db.execute(
        select(func.count(db_models.TestCase.id))
        .where(*conditions)
    )
    total_items = count_result.scalar()
    offset = (page - 1) * size
    items_result = await db.execute(
        select(db_models.TestCase)
        .options(selectinload(db_models.TestCase.steps))
        .where(*conditions)
        .order_by(db_models.TestCase.id.desc())
        .offset(offset)
        .limit(size)
    )
    items = items_result.scalars().all()
    return {"total_items": total_items, "items": items}

async def get_all_test_cases_for_module(
    db: AsyncSession, module_id: int, case_kind: str | None = None,
) -> list[db_models.TestCase]:
    """获取模块及其下级模块的所有测试用例"""
    from app.crud.module import get_module_descendants

    module_ids = await get_module_descendants(db, module_id)
    conditions = [db_models.TestCase.module_id.in_(module_ids), *_case_kind_filter(case_kind)]
    result = await db.execute(
        select(db_models.TestCase)
        .options(selectinload(db_models.TestCase.steps))
        .where(*conditions)
        .order_by(db_models.TestCase.id.desc())
    )
    return result.scalars().all()

async def get_all_test_cases_for_module_paginated(
    db: AsyncSession, module_id: int, page: int = 1, size: int = 20,
    case_kind: str | None = None,
) -> dict[str, any]:
    """获取模块及其下级模块的所有测试用例（分页）"""
    from app.crud.module import get_module_descendants

    module_ids = await get_module_descendants(db, module_id)
    conditions = [db_models.TestCase.module_id.in_(module_ids), *_case_kind_filter(case_kind)]
    count_result = await db.execute(
        select(func.count(db_models.TestCase.id))
        .where(*conditions)
    )
    total_items = count_result.scalar()
    offset = (page - 1) * size
    items_result = await db.execute(
        select(db_models.TestCase)
        .options(selectinload(db_models.TestCase.steps))
        .where(*conditions)
        .order_by(db_models.TestCase.id.desc())
        .offset(offset)
        .limit(size)
    )
    items = items_result.scalars().all()
    return {"total_items": total_items, "items": items}

async def search_test_cases(
    db: AsyncSession, project_id: int, query: str, page: int = 1, size: int = 20,
    case_kind: str | None = None,
) -> dict[str, any]:
    """根据名称和描述搜索测试用例"""
    conditions = [db_models.TestCase.project_id == project_id, *_case_kind_filter(case_kind)]
    if query:
        like = f"%{query}%"
        conditions.append(
            (db_models.TestCase.name.ilike(like)) | (db_models.TestCase.description.ilike(like))
        )

    count_result = await db.execute(
        select(func.count(db_models.TestCase.id)).where(*conditions)
    )
    total = count_result.scalar()

    items_result = await db.execute(
        select(db_models.TestCase)
        .options(selectinload(db_models.TestCase.steps))
        .where(*conditions)
        .order_by(db_models.TestCase.id.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    items = items_result.scalars().all()
    return {"total_items": total, "items": items}

async def update_test_case(
    db: AsyncSession,
    case_id: int,
    case: models.TestCaseUpdate,
    *,
    revision_user_id: int | None = None,
    revision_source: str = "page",
    revision_conversation_id: int | None = None,
    revision_summary: str | None = None,
) -> db_models.TestCase | None:
    """更新测试用例（单事务）

    034：``revision_user_id`` 非空时写一条 CaseRevision（before/after 快照；FR-015）。
    """
    db_case = await get_test_case(db, case_id)
    if not db_case:
        return None

    # 034：变更留痕快照（在改写前捕获）
    _before_snapshot = None
    if revision_user_id is not None:
        _before_snapshot = {
            "name": db_case.name,
            "priority": db_case.priority,
            "api_spec": db_case.api_spec,
            "steps": [
                {"description": s.description or "", "expected": s.parsed_result or ""}
                for s in sorted(db_case.steps or [], key=lambda x: x.step_order)
            ],
        }

    # 更新基本信息
    db_case.name = case.name
    db_case.description = case.description
    db_case.module_id = case.module_id
    _kind_fields = getattr(case, "model_fields_set", set()) or set()
    if "priority" in _kind_fields and getattr(case, "priority", None) is not None:
        db_case.priority = case.priority
    if "tags" in _kind_fields:
        db_case.tags = case.tags
    requested_kind = getattr(case, "case_kind", None)
    if requested_kind in ("functional", "ui", "api"):
        db_case.case_kind = requested_kind
    if getattr(case, "api_spec", None) is not None:
        db_case.api_spec = case.api_spec

    # 039：参数声明/数据集绑定（仅更新请求中显式出现的字段，避免全量 PUT 误清）
    fields_set = getattr(case, "model_fields_set", set()) or set()
    if "parameters" in fields_set:
        db_case.parameters = case.parameters
    if "dataset_id" in fields_set:
        db_case.dataset_id = case.dataset_id
    if "dataset_mode" in fields_set:
        db_case.dataset_mode = case.dataset_mode or "sequential"
    if "loop_count" in fields_set:
        db_case.loop_count = case.loop_count or 1
    if "fail_fast" in fields_set:
        db_case.fail_fast = bool(case.fail_fast)

    # Preserve learned locators across step rewrite (match by step_order)
    old_learned = {
        s.step_order: getattr(s, "learned_locator", None)
        for s in (db_case.steps or [])
        if getattr(s, "learned_locator", None)
    }
    old_healed = {
        s.step_order: getattr(s, "healed_selector", None)
        for s in (db_case.steps or [])
        if getattr(s, "healed_selector", None)
    }
    old_cacheable = {
        s.step_order: getattr(s, "cacheable", True)
        for s in (db_case.steps or [])
    }
    old_structured = {
        s.step_order: getattr(s, "structured_step", None)
        for s in (db_case.steps or [])
        if getattr(s, "structured_step", None)
    }

    # 删除旧步骤并创建新步骤（单事务）
    await delete_steps_for_case(db, case_id)

    # Steps changed → invalidate solidified Playwright script
    from core.compiled_script import clear_compiled_script
    clear_compiled_script(db_case)

    for step_data in case.steps:
        fields_set = getattr(step_data, "model_fields_set", None) or set()
        if "learned_locator" in fields_set:
            learned = step_data.learned_locator
        else:
            learned = old_learned.get(step_data.step_order)
        if "healed_selector" in fields_set:
            healed = step_data.healed_selector
        else:
            healed = getattr(step_data, "healed_selector", None) or old_healed.get(step_data.step_order)
        if "cacheable" in fields_set:
            cacheable = bool(getattr(step_data, "cacheable", True))
        else:
            cacheable = bool(old_cacheable.get(step_data.step_order, True))
        if "structured_step" in fields_set:
            structured = step_data.structured_step
        else:
            structured = getattr(step_data, "structured_step", None) or old_structured.get(step_data.step_order)
        if not structured and step_data.description:
            from core.step_normalize import parse_instant_to_structured
            structured = parse_instant_to_structured(step_data.description)
        db_step = db_models.TestStep(
            case_id=case_id,
            step_order=step_data.step_order,
            description=step_data.description,
            parsed_result=step_data.parsed_result,
            retry_max=int(getattr(step_data, "retry_max", 0) or 0),
            retry_delay=float(getattr(step_data, "retry_delay", 1.0) or 0.0),
            assertions=list(getattr(step_data, "assertions", None) or []),
            healed_selector=healed,
            learned_locator=learned,
            structured_step=structured if isinstance(structured, dict) else None,
            cacheable=cacheable,
        )
        db.add(db_step)

    await db.commit()
    await db.refresh(db_case)

    # 034：写变更记录（FR-015；source=chat/page）
    if revision_user_id is not None and _before_snapshot is not None:
        db.add(db_models.CaseRevision(
            case_id=case_id,
            user_id=revision_user_id,
            source=revision_source,
            conversation_id=revision_conversation_id,
            before_snapshot=_before_snapshot,
            after_snapshot={
                "name": db_case.name,
                "priority": db_case.priority,
                "api_spec": db_case.api_spec,
                "steps": [
                    {"description": s.description or "", "expected": s.parsed_result or ""}
                    for s in sorted(db_case.steps or [], key=lambda x: x.step_order)
                ],
            },
            summary=revision_summary,
        ))
        await db.commit()
        await db.refresh(db_case)
    # 040：用例内容变更后，关联 AI 分析标记「可能过期」（不自动重算）
    try:
        from app.crud import api_ai as _crud_api_ai
        await _crud_api_ai.mark_stale_for_case(db, case_id)
    except Exception:
        pass
    return db_case


async def update_test_case_is_init(db: AsyncSession, case_id: int, is_init: bool) -> db_models.TestCase | None:
    """切换测试用例的初始化标记"""
    db_case = await get_test_case(db, case_id)
    if not db_case:
        return None
    db_case.is_init = is_init
    await db.commit()
    await db.refresh(db_case)
    return db_case


async def get_init_test_cases(
    db: AsyncSession, project_id: int, case_kind: str | None = None,
) -> list[db_models.TestCase]:
    """获取项目下所有标记为初始化的测试用例"""
    conditions = [
        db_models.TestCase.project_id == project_id,
        db_models.TestCase.is_init == True,
        *_case_kind_filter(case_kind),
    ]
    result = await db.execute(
        select(db_models.TestCase)
        .options(selectinload(db_models.TestCase.steps))
        .where(*conditions)
        .order_by(db_models.TestCase.created_at.desc())
    )
    return result.scalars().all()


_UNSET = object()


async def update_case_dataset(
    db: AsyncSession,
    case_id: int,
    *,
    parameters=_UNSET,
    dataset_id=_UNSET,
    dataset_mode=_UNSET,
    loop_count=_UNSET,
    fail_fast=_UNSET,
) -> tuple[db_models.TestCase | None, int | None]:
    """039：专用数据集绑定更新（不重建步骤）。

    Returns ``(case, previous_dataset_id)``；未提供任何字段时视为无变化。
    任何绑定/参数变化都会清除固化脚本（含 meta）。
    """
    from core.compiled_script import clear_compiled_script

    db_case = await get_test_case(db, case_id)
    if not db_case:
        return None, None
    previous_dataset_id = db_case.dataset_id
    changed = False
    if parameters is not _UNSET:
        db_case.parameters = parameters
        changed = True
    if dataset_id is not _UNSET:
        db_case.dataset_id = dataset_id
        changed = True
    if dataset_mode is not _UNSET:
        db_case.dataset_mode = dataset_mode or "sequential"
        changed = True
    if loop_count is not _UNSET:
        db_case.loop_count = loop_count or 1
        changed = True
    if fail_fast is not _UNSET:
        db_case.fail_fast = bool(fail_fast)
        changed = True
    if changed:
        clear_compiled_script(db_case)
    await db.commit()
    await db.refresh(db_case)
    return db_case, previous_dataset_id


async def delete_test_case(db: AsyncSession, case_id: int) -> dict[str, str] | None:
    """删除测试用例（步骤一起删，运行记录保留但解除关联）"""
    db_case = await get_test_case(db, case_id)
    if not db_case:
        return None

    # 删除关联的步骤
    await delete_steps_for_case(db, case_id)

    # 解除运行记录的外键关联（保留报告记录）
    await db.execute(text("UPDATE test_runs SET case_id = NULL WHERE case_id = :cid"), {"cid": case_id})

    # 040：变更记录随用例删除（case_revisions.case_id 非空外键，否则删除 500）
    await db.execute(delete(db_models.CaseRevision).where(db_models.CaseRevision.case_id == case_id))

    await db.delete(db_case)
    await db.commit()
    return {"message": f"测试用例 {case_id} 及其步骤已删除。"}
