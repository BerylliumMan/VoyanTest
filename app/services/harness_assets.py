"""098 Harness 用例资产服务：用例详情、读写、健康统计与确定性断言建议。

写入函数同时支持 `dry_run=True`（审批前预演，不落库、不写变更），工具层
`prepare_write` / `apply_write` 复用同一份校验与快照逻辑。
"""

from __future__ import annotations

import copy
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy import select

from app import models
from app.crud import testcase as crud
from app.db_models import (
    Project,
    RunBatch,
    TestCase,
    TestRun,
    TestStep,
)
from app.services.access import ensure_project_access
from app.services.harness_changes import record_change
from app.tz import now as tz_now

CASE_KINDS = ("functional", "ui", "api")
PRIORITIES = ("low", "medium", "high", "critical")
UI_ASSERTION_TYPES = frozenset(
    {
        "url_contains",
        "url_matches",
        "title_contains",
        "heading_contains",
        "text_contains",
        "text_matches",
        "element_visible",
        "element_count",
        "input_value",
        "js_expression",
    }
)
RECENT_DAYS = 7
_MISSING = object()


def _detail(case: TestCase, steps: list[TestStep]) -> dict:
    ordered = sorted(steps, key=lambda s: (s.step_order, s.id or 0))
    return {
        "id": case.id,
        "project_id": case.project_id,
        "project_case_number": case.project_case_number,
        "name": case.name,
        "description": case.description or "",
        "case_kind": case.case_kind or "functional",
        "module_id": case.module_id,
        "tags": case.tags,
        "priority": case.priority or "medium",
        "is_init": bool(case.is_init),
        "api_spec": copy.deepcopy(case.api_spec) if isinstance(case.api_spec, dict) else None,
        "parameters": copy.deepcopy(case.parameters),
        "dataset_id": case.dataset_id,
        "dataset_mode": case.dataset_mode,
        "loop_count": case.loop_count,
        "fail_fast": bool(case.fail_fast),
        "compiled": bool(case.compiled_script),
        "steps": [
            {
                "id": s.id,
                "step_order": s.step_order,
                "description": s.description or "",
                "parsed_result": s.parsed_result or "",
                "assertions": copy.deepcopy(s.assertions or []),
                "structured_step": copy.deepcopy(s.structured_step),
                "learned_locator": copy.deepcopy(s.learned_locator),
                "healed_selector": s.healed_selector,
                "cacheable": bool(s.cacheable),
                "retry_max": int(s.retry_max or 0),
                "retry_delay": float(s.retry_delay if s.retry_delay is not None else 1.0),
            }
            for s in ordered
        ],
        "created_at": case.created_at.isoformat() if case.created_at else None,
        "updated_at": case.updated_at.isoformat() if case.updated_at else None,
    }


def _steps_to_payload(steps: list[TestStep]) -> list[dict]:
    ordered = sorted(steps, key=lambda s: (s.step_order, s.id or 0))
    return [
        {
            "step_order": s.step_order,
            "description": s.description or "",
            "parsed_result": s.parsed_result or "",
            "assertions": copy.deepcopy(s.assertions or []),
            "structured_step": copy.deepcopy(s.structured_step),
            "learned_locator": copy.deepcopy(s.learned_locator),
            "healed_selector": s.healed_selector,
            "cacheable": bool(s.cacheable),
            "retry_max": int(s.retry_max or 0),
            "retry_delay": float(s.retry_delay if s.retry_delay is not None else 1.0),
        }
        for s in ordered
    ]


def _snapshot_case(case: TestCase) -> dict:
    return {
        "name": case.name,
        "description": case.description or "",
        "case_kind": case.case_kind or "functional",
        "module_id": case.module_id,
        "tags": case.tags,
        "priority": case.priority or "medium",
        "steps": _steps_to_payload(list(case.steps or [])),
        "api_spec": copy.deepcopy(case.api_spec) if isinstance(case.api_spec, dict) else None,
    }


def _snapshot_values(
    *,
    name: str,
    description: str,
    case_kind: str,
    module_id: int | None,
    tags: str | None,
    priority: str,
    steps: list[dict],
    api_spec: dict | None,
) -> dict:
    return {
        "name": name,
        "description": description or "",
        "case_kind": case_kind,
        "module_id": module_id,
        "tags": tags,
        "priority": priority,
        "steps": copy.deepcopy(steps),
        "api_spec": copy.deepcopy(api_spec) if isinstance(api_spec, dict) else None,
    }


def _bad_request(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


async def _load_case(db, user, case_id: int) -> TestCase:
    case = await crud.get_test_case(db, int(case_id))
    if case is None:
        raise HTTPException(status_code=404, detail="用例不存在")
    ensure_project_access(user, case.project_id)
    return case


async def get_case_detail(db, user, case_id: int) -> dict:
    case = await _load_case(db, user, case_id)
    return _detail(case, list(case.steps or []))


# ── 步骤规范化 ──────────────────────────────────────────────


def _clean_tags(tags: Any) -> str | None:
    if tags is None:
        return None
    if isinstance(tags, (list, tuple, set)):
        parts = [str(x).strip() for x in tags if str(x).strip()]
        return ",".join(parts) if parts else None
    text = str(tags).strip()
    return text or None


def _check_priority(priority: Any, default: str = "medium") -> str:
    if priority is None:
        return default
    value = str(priority).strip().lower()
    if value not in PRIORITIES:
        raise _bad_request(f"priority 非法: {priority!r}（可选 {'/'.join(PRIORITIES)}）")
    return value


def _describe(order: int, action: str, structured: dict | None, raw: dict) -> str:
    s = structured or {}
    target = str(s.get("target_name") or raw.get("target") or raw.get("target_name") or "").strip()
    value = s.get("value")
    value_s = "" if value is None else str(value).strip()
    url = str(raw.get("url") or s.get("url") or "").strip()
    if action == "goto":
        dest = url or value_s
        return f"打开 {dest}" if dest else "打开页面"
    if action in ("click", "double_click", "right_click", "hover"):
        label = {"click": "点击", "double_click": "双击", "right_click": "右键点击", "hover": "悬停"}[action]
        return f"{label}「{target}」" if target else label
    if action == "fill":
        if target and value_s:
            return f"在「{target}」输入 {value_s}"
        if target:
            return f"在「{target}」输入"
        return "输入内容"
    if action == "select":
        return f"在「{target}」选择 {value_s}".strip()
    if action == "wait":
        return f"等待 {value_s}s" if value_s else "等待页面稳定"
    if action == "press_key":
        return f"按键 {value_s}" if value_s else "按键"
    if action in ("assert_text", "assert_visible"):
        return f"验证 {value_s or target}".strip()
    if action == "dialog":
        return f"处理弹窗（{value_s or 'accept'}）"
    if action in ("upload", "drop"):
        return f"上传文件 {value_s}".strip()
    return ""


def _check_assertion_item(assertion: Any, *, kind: str, where: str) -> dict:
    if not isinstance(assertion, dict):
        raise _bad_request(f"{where} 断言必须是对象")
    item = copy.deepcopy(assertion)
    atype = str(item.get("type") or "").strip()
    if not atype:
        raise _bad_request(f"{where} 断言缺少 type")
    if kind == "ui" and atype not in UI_ASSERTION_TYPES:
        raise _bad_request(f"{where} 断言 type 非法: {atype!r}")
    return item


def _normalize_ui_steps(raw_steps: Any, *, kind: str = "ui") -> list[dict]:
    from core.step_normalize import coerce_structured_step, parse_instant_to_structured

    if raw_steps is None:
        return []
    if not isinstance(raw_steps, list):
        raise _bad_request("steps 必须是数组")
    out: list[dict] = []
    seen_orders: set[int] = set()
    for idx, raw in enumerate(raw_steps):
        order = idx + 1
        if isinstance(raw, str):
            description = raw.strip()
            if not description:
                raise _bad_request(f"steps[{idx}] 描述为空")
            structured = parse_instant_to_structured(description)
            action = str((structured or {}).get("action") or "")
            assertions: list[dict] = []
            raw_dict: dict = {"description": description}
        elif isinstance(raw, dict):
            raw_dict = raw
            try:
                order = int(raw.get("step_order") or raw.get("order") or (idx + 1))
            except (TypeError, ValueError):
                raise _bad_request(f"steps[{idx}].step_order 必须是整数") from None
            if order <= 0:
                raise _bad_request(f"steps[{idx}].step_order 必须大于 0")
            raw_action = raw.get("action")
            action = str(raw_action or "").strip()
            if action:
                from core.step_normalize import _ACTION_ALIASES, UI_ACTIONS

                canonical = _ACTION_ALIASES.get(action.lower(), action.lower())
                if canonical not in UI_ACTIONS:
                    raise _bad_request(f"steps[{idx}] 的 action 非法: {action!r}")
            assertions_raw = raw.get("assertions") or []
            if not isinstance(assertions_raw, list):
                raise _bad_request(f"steps[{idx}].assertions 必须是数组")
            assertions = [
                _check_assertion_item(a, kind=kind, where=f"steps[{idx}].assertions[{j}]")
                for j, a in enumerate(assertions_raw)
            ]
            description = str(raw.get("description") or raw.get("desc") or "").strip()
            pre_structured = raw.get("structured_step") if isinstance(raw.get("structured_step"), dict) else None
            if pre_structured:
                structured = copy.deepcopy(pre_structured)
                action = str(structured.get("action") or action or "")
            else:
                coerce_input = {k: v for k, v in raw.items() if k not in ("assertions", "description", "step_order", "order")}
                url = str(raw.get("url") or "").strip()
                if action in ("goto", "navigate", "open") and url and not coerce_input.get("value"):
                    coerce_input["value"] = url
                structured = coerce_structured_step(coerce_input)
                if url and action in ("goto", "navigate", "open") and isinstance(structured, dict):
                    structured["url"] = url
                if not action and isinstance(structured, dict):
                    action = str(structured.get("action") or "")
            if not description:
                description = _describe(order, action, structured, raw)
            if not description:
                raise _bad_request(f"steps[{idx}] 缺少 description 或可识别的 action")
        else:
            raise _bad_request(f"steps[{idx}] 必须是对象或字符串")
        if order in seen_orders:
            raise _bad_request(f"steps 中 step_order 重复: {order}")
        seen_orders.add(order)
        if len(description) > 2000:
            raise _bad_request(f"steps[{idx}].description 超过 2000 字符")
        out.append(
            {
                "step_order": order,
                "description": description,
                "parsed_result": str(raw_dict.get("parsed_result") or raw_dict.get("expected") or ""),
                "assertions": assertions,
                "structured_step": structured if isinstance(structured, dict) else None,
                "learned_locator": (
                    copy.deepcopy(raw_dict.get("learned_locator"))
                    if isinstance(raw_dict.get("learned_locator"), dict)
                    else None
                ),
                "cacheable": bool(raw_dict.get("cacheable", True)),
                "retry_max": max(0, int(raw_dict.get("retry_max") or 0)),
                "retry_delay": max(0.0, float(raw_dict.get("retry_delay") or 0.0)),
            }
        )
    return out


def _normalize_api_spec(api_spec: Any) -> dict:
    from core.api_spec import ApiSpecError, normalize_api_spec, validate_api_spec

    if not isinstance(api_spec, dict):
        raise _bad_request("接口用例必须提供 api_spec 对象")
    try:
        normalized = normalize_api_spec(copy.deepcopy(api_spec))
    except ApiSpecError as exc:
        raise _bad_request(f"api_spec 非法: {exc}") from None
    problems = validate_api_spec(normalized)
    if problems:
        raise _bad_request("api_spec 校验失败: " + "；".join(problems[:5]))
    return normalized


def _validate_steps_for_kind(steps: list[dict], kind: str) -> list[dict]:
    if kind != "ui":
        # functional 用例的断言类型不做 UI 白名单限制
        for i, step in enumerate(steps):
            for j, item in enumerate(step.get("assertions") or []):
                step["assertions"][j] = _check_assertion_item(item, kind=kind, where=f"steps[{i}].assertions[{j}]")
    return steps


def _steps_create_payload(steps: list[dict]) -> list[models.TestStepCreatePayload]:
    out = []
    for s in steps:
        out.append(
            models.TestStepCreatePayload(
                step_order=s["step_order"],
                description=s["description"],
                parsed_result=s.get("parsed_result") or "",
                retry_max=s.get("retry_max") or 0,
                retry_delay=s.get("retry_delay") or 0.0,
                assertions=s.get("assertions") or [],
                structured_step=s.get("structured_step"),
                learned_locator=s.get("learned_locator"),
                cacheable=bool(s.get("cacheable", True)),
            )
        )
    return out


def _steps_update_payload(steps: list[dict]) -> list[models.TestStepUpdate]:
    out = []
    for s in steps:
        out.append(
            models.TestStepUpdate(
                step_order=s["step_order"],
                description=s["description"],
                parsed_result=s.get("parsed_result") or "",
                retry_max=s.get("retry_max") or 0,
                retry_delay=s.get("retry_delay") or 0.0,
                assertions=s.get("assertions") or [],
                structured_step=s.get("structured_step"),
                learned_locator=s.get("learned_locator"),
                healed_selector=s.get("healed_selector"),
                cacheable=bool(s.get("cacheable", True)),
            )
        )
    return out


# ── 写服务 ──────────────────────────────────────────────────


def _result(data: dict, summary: str) -> dict:
    return {"ok": True, "summary": summary, "data": data}


async def create_case_from_args(
    db,
    user,
    *,
    project_id: int,
    name: str,
    description: str | None = None,
    case_kind: str = "functional",
    steps: list[dict] | None = None,
    api_spec: dict | None = None,
    module_id: int | None = None,
    tags: str | list[str] | None = None,
    priority: str | None = None,
    session_id: str | None = None,
    dry_run: bool = False,
) -> dict:
    project = await db.get(Project, int(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    ensure_project_access(user, project.id)

    name_s = str(name or "").strip()
    if not name_s:
        raise _bad_request("用例名称不能为空")
    if len(name_s) > 255:
        raise _bad_request("用例名称不能超过 255 字符")
    kind = str(case_kind or "functional").strip().lower()
    if kind not in CASE_KINDS:
        raise _bad_request(f"case_kind 非法: {case_kind!r}（可选 {'/'.join(CASE_KINDS)}）")
    prio = _check_priority(priority)
    tags_s = _clean_tags(tags)

    norm_steps: list[dict] = []
    norm_api: dict | None = None
    if kind == "api":
        if api_spec is None:
            raise _bad_request("接口用例必须提供 api_spec")
        norm_api = _normalize_api_spec(api_spec)
    else:
        norm_steps = _validate_steps_for_kind(_normalize_ui_steps(steps or [], kind=kind), kind)

    after = _snapshot_values(
        name=name_s,
        description=description or "",
        case_kind=kind,
        module_id=module_id,
        tags=tags_s,
        priority=prio,
        steps=norm_steps,
        api_spec=norm_api,
    )
    changes = [{"action": "create", "entity_type": "case", "name": name_s, "project_id": project.id}]
    if dry_run:
        return _result(
            {
                "entity_type": "case",
                "entity_id": None,
                "action": "create",
                "project_id": project.id,
                "before": None,
                "after": after,
                "changes": changes,
            },
            f"预演新建用例「{name_s}」",
        )

    payload = models.TestCaseCreate(
        project_id=project.id,
        module_id=module_id,
        name=name_s,
        description=description or None,
        case_kind=kind,
        tags=tags_s,
        priority=prio,
        api_spec=norm_api,
        steps=_steps_create_payload(norm_steps),
    )
    created = await crud.create_test_case(db, payload)
    refetched = await crud.get_test_case(db, created.id)
    if refetched is None:  # pragma: no cover - 创建后即查
        raise HTTPException(status_code=500, detail="用例创建后读取失败")
    after_saved = _snapshot_case(refetched)
    await record_change(
        db,
        project_id=project.id,
        entity_type="case",
        entity_id=refetched.id,
        action="create",
        session_id=session_id,
        summary=f"新建用例「{name_s}」",
        before=None,
        after=after_saved,
        user_id=getattr(user, "id", None),
    )
    return _result(
        {
            "entity_type": "case",
            "entity_id": refetched.id,
            "action": "create",
            "project_id": project.id,
            "before": None,
            "after": after_saved,
            "changes": changes,
        },
        f"已新建用例「{name_s}」（ID {refetched.id}）",
    )


def _append_assertions(
    *,
    kind: str,
    new_api_spec: dict | None,
    new_steps: list[dict],
    append_assertions: Any,
) -> tuple[dict | None, list[dict]]:
    if not isinstance(append_assertions, list) or not append_assertions:
        raise _bad_request("append_assertions 必须是非空数组")
    if kind == "api":
        spec = copy.deepcopy(new_api_spec) if isinstance(new_api_spec, dict) else None
        if spec is None:
            raise _bad_request("接口用例缺少 api_spec，无法追加断言")
        api_steps = spec.get("steps")
        if not isinstance(api_steps, list) or not api_steps:
            raise _bad_request("api_spec.steps 为空，无法追加断言")
        for idx, item in enumerate(append_assertions):
            if not isinstance(item, dict):
                raise _bad_request(f"append_assertions[{idx}] 必须是对象")
            try:
                order = int(item.get("step_order") or 1)
            except (TypeError, ValueError):
                raise _bad_request(f"append_assertions[{idx}].step_order 必须是整数") from None
            assertion = item.get("assertion", item)
            assertion_dict = _check_assertion_item(assertion, kind="api", where=f"append_assertions[{idx}]")
            if order < 1:
                raise _bad_request(f"append_assertions[{idx}].step_order 必须大于 0")
            target = None
            for step in api_steps:
                if isinstance(step, dict) and int(step.get("order") or 0) == order:
                    target = step
                    break
            if target is None and order - 1 < len(api_steps) and isinstance(api_steps[order - 1], dict):
                target = api_steps[order - 1]
            if target is None:
                raise _bad_request(f"接口步骤 {order} 不存在")
            existing = target.get("assertions")
            if not isinstance(existing, list):
                existing = []
                target["assertions"] = existing
            existing.append(assertion_dict)
        problems = []
        try:
            from core.api_spec import validate_api_spec

            problems = validate_api_spec(spec)
        except Exception:  # noqa: BLE001
            problems = ["api_spec 校验异常"]
        if problems:
            raise _bad_request("追加断言后 api_spec 校验失败: " + "；".join(problems[:5]))
        return spec, new_steps

    if kind not in ("ui", "functional"):
        raise _bad_request(f"case_kind 非法: {kind!r}")
    if not new_steps:
        raise _bad_request("用例没有可追加断言的步骤")
    steps = copy.deepcopy(new_steps)
    for idx, item in enumerate(append_assertions):
        if not isinstance(item, dict):
            raise _bad_request(f"append_assertions[{idx}] 必须是对象")
        try:
            order = int(item.get("step_order") or 1)
        except (TypeError, ValueError):
            raise _bad_request(f"append_assertions[{idx}].step_order 必须是整数") from None
        if order < 1:
            raise _bad_request(f"append_assertions[{idx}].step_order 必须大于 0")
        target = None
        for step in steps:
            if int(step.get("step_order") or 0) == order:
                target = step
                break
        if target is None and order - 1 < len(steps):
            target = steps[order - 1]
        if target is None:
            raise _bad_request(f"步骤 {order} 不存在")
        assertion = item.get("assertion", item)
        assertion_dict = _check_assertion_item(assertion, kind=kind, where=f"append_assertions[{idx}]")
        existing = target.get("assertions")
        if not isinstance(existing, list):
            existing = []
        existing.append(assertion_dict)
        target["assertions"] = existing
    return None, steps


async def update_case_from_args(
    db,
    user,
    case_id: int,
    *,
    patch: dict | None = None,
    session_id: str | None = None,
    dry_run: bool = False,
) -> dict:
    patch = patch or {}
    if not isinstance(patch, dict):
        raise _bad_request("patch 必须是对象")
    case = await _load_case(db, user, case_id)
    before = _snapshot_case(case)
    old_kind = case.case_kind or "functional"

    new_kind = old_kind
    if "case_kind" in patch and patch.get("case_kind") is not None:
        new_kind = str(patch.get("case_kind") or "").strip().lower()
        if new_kind not in CASE_KINDS:
            raise _bad_request(f"case_kind 非法: {patch.get('case_kind')!r}（可选 {'/'.join(CASE_KINDS)}）")

    new_name = case.name
    if "name" in patch:
        new_name = str(patch.get("name") or "").strip()
        if not new_name:
            raise _bad_request("用例名称不能为空")
        if len(new_name) > 255:
            raise _bad_request("用例名称不能超过 255 字符")
    new_description = case.description or ""
    if "description" in patch:
        new_description = str(patch.get("description") or "")
    new_priority = _check_priority(patch.get("priority"), default=case.priority or "medium") if "priority" in patch else (case.priority or "medium")
    new_tags = _clean_tags(patch.get("tags")) if "tags" in patch else case.tags
    new_module_id = patch.get("module_id") if "module_id" in patch else case.module_id
    if new_module_id is not None:
        try:
            new_module_id = int(new_module_id)
        except (TypeError, ValueError):
            raise _bad_request("module_id 必须是整数") from None

    # 现有步骤的完整结构（用于原样重建，避免 crud update 丢失断言/重试/结构化字段）
    old_steps = _steps_to_payload(list(case.steps or []))
    new_steps = copy.deepcopy(old_steps)
    if "steps" in patch:
        if "append_assertions" in patch:
            raise _bad_request("steps 与 append_assertions 不能同时提供")
        new_steps = _validate_steps_for_kind(_normalize_ui_steps(patch.get("steps") or [], kind=new_kind), new_kind)

    new_api_spec = copy.deepcopy(case.api_spec) if isinstance(case.api_spec, dict) else None
    if "api_spec" in patch:
        if patch.get("api_spec") is None:
            if new_kind == "api":
                raise _bad_request("接口用例的 api_spec 不能为空")
            new_api_spec = None
        else:
            new_api_spec = _normalize_api_spec(patch.get("api_spec"))
    if new_kind == "api" and new_api_spec is None:
        raise _bad_request("接口用例必须提供 api_spec")
    if new_kind == "api" and "steps" in patch and patch.get("steps"):
        raise _bad_request("接口用例不支持 steps，请使用 api_spec")

    if "append_assertions" in patch:
        new_api_spec, new_steps = _append_assertions(
            kind=new_kind,
            new_api_spec=new_api_spec,
            new_steps=new_steps,
            append_assertions=patch.get("append_assertions"),
        )

    recognized = {"name", "description", "case_kind", "priority", "tags", "module_id", "steps", "api_spec", "append_assertions"}
    if not any(k in patch for k in recognized):
        raise _bad_request("未提供可更新的字段（支持 name/description/priority/tags/module_id/steps/api_spec/append_assertions）")

    after = _snapshot_values(
        name=new_name,
        description=new_description,
        case_kind=new_kind,
        module_id=new_module_id,
        tags=new_tags,
        priority=new_priority,
        steps=new_steps,
        api_spec=new_api_spec,
    )
    changes = [
        {
            "action": "update",
            "entity_type": "case",
            "entity_id": case.id,
            "fields": sorted(k for k in patch if k in recognized),
        }
    ]
    if dry_run:
        return _result(
            {
                "entity_type": "case",
                "entity_id": case.id,
                "action": "update",
                "project_id": case.project_id,
                "before": before,
                "after": after,
                "changes": changes,
            },
            f"预演更新用例「{new_name}」",
        )

    payload = models.TestCaseUpdate(
        name=new_name,
        description=new_description or None,
        module_id=new_module_id,
        steps=_steps_update_payload(new_steps) if new_kind != "api" else [],
        tags=new_tags,
        priority=new_priority,
        case_kind=new_kind,
        api_spec=new_api_spec if new_kind == "api" else None,
    )
    updated = await crud.update_test_case(
        db,
        case.id,
        payload,
        revision_user_id=getattr(user, "id", None),
        revision_source="harness",
        revision_summary="Harness 修改用例",
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="用例不存在")
    refetched = await crud.get_test_case(db, case.id)
    after_saved = _snapshot_case(refetched or updated)
    await record_change(
        db,
        project_id=case.project_id,
        entity_type="case",
        entity_id=case.id,
        action="update",
        session_id=session_id,
        summary=f"更新用例「{new_name}」",
        before=before,
        after=after_saved,
        user_id=getattr(user, "id", None),
    )
    return _result(
        {
            "entity_type": "case",
            "entity_id": case.id,
            "action": "update",
            "project_id": case.project_id,
            "before": before,
            "after": after_saved,
            "changes": changes,
        },
        f"已更新用例「{new_name}」（ID {case.id}）",
    )


async def delete_case(db, user, case_id: int, *, session_id: str | None = None, dry_run: bool = False) -> dict:
    case = await _load_case(db, user, case_id)
    before = _snapshot_case(case)
    changes = [{"action": "delete", "entity_type": "case", "entity_id": case.id, "name": case.name}]
    if dry_run:
        return _result(
            {
                "entity_type": "case",
                "entity_id": case.id,
                "action": "delete",
                "project_id": case.project_id,
                "before": before,
                "after": None,
                "changes": changes,
            },
            f"预演删除用例「{case.name}」（ID {case.id}）",
        )
    if not dry_run:
        await crud.delete_test_case(db, case.id)
        await record_change(
            db,
            project_id=case.project_id,
            entity_type="case",
            entity_id=case.id,
            action="delete",
            session_id=session_id,
            summary=f"删除用例「{case.name}」",
            before=before,
            after=None,
            user_id=getattr(user, "id", None),
        )
    return _result(
        {
            "entity_type": "case",
            "entity_id": case.id,
            "action": "delete",
            "project_id": case.project_id,
            "before": before,
            "after": None,
            "changes": changes,
        },
        f"已删除用例「{case.name}」（ID {case.id}）",
    )


# ── 健康统计与断言建议 ──────────────────────────────────────


def _api_steps(case: TestCase) -> list[dict]:
    spec = case.api_spec if isinstance(case.api_spec, dict) else {}
    steps = spec.get("steps") if isinstance(spec.get("steps"), list) else []
    return [s for s in steps if isinstance(s, dict)]


def _aware_dt(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


async def case_health(db, project_id: int, *, user=None) -> dict:
    project = await db.get(Project, int(project_id))
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    if user is not None:
        ensure_project_access(user, project.id)
    cases = (
        await db.execute(
            select(TestCase).where(TestCase.project_id == project.id).order_by(TestCase.id.asc())
        )
    ).scalars().all()
    case_ids = [c.id for c in cases]
    steps_by_case: dict[int, list[TestStep]] = defaultdict(list)
    if case_ids:
        rows = (
            await db.execute(
                select(TestStep).where(TestStep.case_id.in_(case_ids)).order_by(TestStep.step_order.asc())
            )
        ).scalars().all()
        for row in rows:
            steps_by_case[row.case_id].append(row)

    by_kind = {"functional": 0, "ui": 0, "api": 0}
    total_assertions = 0
    steps_total = 0
    steps_with_assertions = 0
    cases_without_assertions: list[dict] = []
    cases_without_steps: list[dict] = []
    for case in cases:
        kind = case.case_kind or "functional"
        if kind in by_kind:
            by_kind[kind] += 1
        if kind == "api":
            step_list = _api_steps(case)
            has_assertion = any(bool(s.get("assertions")) for s in step_list)
            step_count = len(step_list)
            assert_step_count = sum(1 for s in step_list if s.get("assertions"))
            total_assertions += sum(len(s.get("assertions") or []) for s in step_list)
        else:
            db_steps = steps_by_case.get(case.id, [])
            step_count = len(db_steps)
            has_assertion = any(bool(s.assertions) for s in db_steps)
            assert_step_count = sum(1 for s in db_steps if s.assertions)
            total_assertions += sum(len(s.assertions or []) for s in db_steps)
        steps_total += step_count
        steps_with_assertions += assert_step_count
        if not has_assertion:
            cases_without_assertions.append({"case_id": case.id, "name": case.name, "case_kind": kind})
        if step_count == 0:
            cases_without_steps.append({"case_id": case.id, "name": case.name, "case_kind": kind})

    # 未执行过任何批次 run 的用例（含仅在其他项目执行过的；按项目批次归属）
    never_run = 0
    never_run_ids: list[int] = []
    if case_ids:
        executed_rows = (
            await db.execute(
                select(TestRun.case_id)
                .join(RunBatch, TestRun.batch_id == RunBatch.id)
                .where(RunBatch.project_id == project.id, TestRun.case_id.in_(case_ids))
            )
        ).all()
        executed_ids = {int(row[0]) for row in executed_rows if row[0] is not None}
        never_run_ids = [c.id for c in cases if c.id not in executed_ids]
        never_run = len(never_run_ids)

    # 近 7 天失败 run 聚合（按项目批次归属；时间过滤在应用层完成，兼容 SQLite/PostgreSQL）
    recently_failing = 0
    recently_failing_cases: list[dict] = []
    if case_ids:
        now = tz_now()
        cutoff = now - timedelta(days=RECENT_DAYS)
        rows = (
            await db.execute(
                select(
                    TestRun.case_id,
                    TestRun.start_time,
                    TestRun.end_time,
                    TestCase.name,
                    TestRun.display_name,
                )
                .join(RunBatch, TestRun.batch_id == RunBatch.id)
                .outerjoin(TestCase, TestRun.case_id == TestCase.id)
                .where(RunBatch.project_id == project.id, TestRun.status == "failed")
            )
        ).all()
        agg: dict[int | None, dict] = {}
        for case_id, start_time, end_time, case_name, display_name in rows:
            ts = _aware_dt(end_time) or _aware_dt(start_time)
            if ts is None or ts < _aware_dt(cutoff):
                continue
            recently_failing += 1
            if case_id is None:
                continue
            entry = agg.setdefault(
                case_id,
                {
                    "case_id": case_id,
                    "case_name": case_name or display_name or f"用例 {case_id}",
                    "failed_count": 0,
                    "last_failed_at": None,
                },
            )
            entry["failed_count"] += 1
            if entry["last_failed_at"] is None or ts > entry["last_failed_at"]:
                entry["last_failed_at"] = ts
        recently_failing_cases = [
            {
                **item,
                "last_failed_at": item["last_failed_at"].isoformat() if item["last_failed_at"] else None,
            }
            for item in sorted(agg.values(), key=lambda e: (-e["failed_count"], e["case_id"]))
        ]

    return {
        "project_id": project.id,
        "total": len(cases),
        "by_kind": by_kind,
        "steps_total": steps_total,
        "steps_with_assertions": steps_with_assertions,
        "assertions_total": total_assertions,
        "cases_without_assertions": len(cases_without_assertions),
        "cases_without_steps": len(cases_without_steps),
        "never_run": never_run,
        "never_run_ids": never_run_ids,
        "recently_failing": recently_failing,
        "recently_failing_cases": recently_failing_cases,
        "cases_without_assertions_list": cases_without_assertions[:10],
        "cases_without_steps_list": cases_without_steps[:10],
    }


def _ui_suggestion(step: TestStep) -> tuple[dict, str] | None:
    ss = step.structured_step if isinstance(step.structured_step, dict) else {}
    action = str(ss.get("action") or "").strip()
    value = ss.get("value")
    value_s = str(value).strip() if value is not None else ""
    if action == "goto":
        url = str(ss.get("url") or value_s or "").strip()
        if url:
            path = urlsplit(url).path or "/"
            return (
                {"type": "url_contains", "value": path},
                f"打开页面后应校验 URL 包含 {path}",
            )
        return None
    target = str(ss.get("target_name") or "").strip()
    text = target or value_s
    if not text:
        # 无结构化动作时回退到步骤描述（确定性，不调用 LLM）
        text = str(step.description or "").strip()
    if text:
        return (
            {"type": "text_contains", "value": text},
            f"步骤「{step.description or step.step_order}」后应校验页面出现「{text}」",
        )
    return None


async def suggest_case_assertions(db, user, case_id: int) -> dict:
    case = await _load_case(db, user, case_id)
    kind = case.case_kind or "functional"
    suggestions: list[dict] = []
    if kind == "api":
        for idx, step in enumerate(_api_steps(case)):
            if step.get("assertions"):
                continue
            try:
                order = int(step.get("order") or (idx + 1))
            except (TypeError, ValueError):
                order = idx + 1
            request = step.get("request") if isinstance(step.get("request"), dict) else {}
            method = str(request.get("method") or "GET").upper()
            suggestions.append(
                {
                    "step_order": order,
                    "assertion": {
                        "name": "状态码 200",
                        "type": "status_code",
                        "condition": "equals",
                        "expected": "200",
                        "enable": True,
                    },
                    "reason": f"{method} 步骤「{step.get('name') or order}」尚未配置断言，建议先校验 HTTP 200 状态码",
                }
            )
        return {"case_id": case.id, "case_kind": kind, "suggestions": suggestions}

    for step in sorted(list(case.steps or []), key=lambda s: (s.step_order, s.id or 0)):
        if step.assertions:
            continue
        suggestion = _ui_suggestion(step)
        if suggestion is None:
            continue
        assertion, reason = suggestion
        suggestions.append(
            {
                "step_order": step.step_order,
                "assertion": assertion,
                "reason": reason,
            }
        )
    return {"case_id": case.id, "case_kind": kind, "suggestions": suggestions}
