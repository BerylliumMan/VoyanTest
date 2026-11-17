"""063：后端代码生成接口用例。

在「仓库同步 → api_definitions」之后，为没有用例（或只有自动用例）的接口
批量生成基础接口用例。复用 047 的规则生成器与落库结构，不覆盖人工用例。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.api_test import ApiDefinition
from app.models.testcase import TestCase
from app.services.api_auto_cases import (
    _auto_cases_created_today,
    _build_case,
    _generate_drafts,
)
from app.services.api_case_auth import find_login_definition, needs_auth
from app.tz import now as tz_now

logger = logging.getLogger(__name__)

VALID_MODES = {"missing", "all"}
VALID_ENGINES = {"rules", "llm"}


@dataclass
class CoverageStats:
    total_definitions: int = 0
    covered_definitions: int = 0
    auto_generated_definitions: int = 0
    uncovered_definitions: int = 0
    auto_cases: int = 0

    def as_dict(self, project_id: int) -> dict:
        ratio = (
            round(self.covered_definitions / self.total_definitions, 4)
            if self.total_definitions
            else 0.0
        )
        return {
            "project_id": project_id,
            **self.__dict__,
            "coverage_ratio": ratio,
        }


def _is_auto_case(spec: dict | None) -> bool:
    if not isinstance(spec, dict):
        return False
    meta = spec.get("meta") or {}
    return bool(isinstance(meta, dict) and meta.get("auto_generated"))


async def _load_case_map(
    db: AsyncSession, project_id: int
) -> dict[int, list[TestCase]]:
    rows = (
        await db.execute(
            select(TestCase).where(
                TestCase.project_id == project_id,
                TestCase.case_kind == "api",
                TestCase.status == "active",
            )
        )
    ).scalars()
    out: dict[int, list[TestCase]] = {}
    for case in rows:
        if case.api_definition_id is None:
            continue
        out.setdefault(int(case.api_definition_id), []).append(case)
    return out


async def coverage_stats(db: AsyncSession, project_id: int) -> dict:
    definitions = (
        await db.execute(
            select(ApiDefinition).where(
                ApiDefinition.project_id == project_id,
                ApiDefinition.status == "active",
            )
        )
    ).scalars().all()
    case_map = await _load_case_map(db, project_id)
    stats = CoverageStats(total_definitions=len(definitions))
    for definition in definitions:
        cases = case_map.get(int(definition.id), [])
        if cases:
            stats.covered_definitions += 1
        else:
            stats.uncovered_definitions += 1
        if any(_is_auto_case(c.api_spec) for c in cases):
            stats.auto_generated_definitions += 1
        stats.auto_cases += sum(1 for c in cases if _is_auto_case(c.api_spec))
    return stats.as_dict(project_id)


async def bulk_generate_cases(
    db: AsyncSession,
    *,
    project_id: int,
    mode: str = "missing",
    max_definitions: int | None = None,
    max_each: int | None = None,
    dry_run: bool = False,
    engine: str = "rules",
    auto_source: str = "manual_bulk",
    now=None,
) -> dict:
    """批量生成接口用例；返回统计，不负责 commit。"""
    started = time.monotonic()
    mode = (mode or "missing").strip().lower()
    engine = (engine or "rules").strip().lower()
    if mode not in VALID_MODES:
        raise ValueError(f"mode 必须是 {sorted(VALID_MODES)}")
    if engine not in VALID_ENGINES:
        raise ValueError(f"engine 必须是 {sorted(VALID_ENGINES)}")

    settings = get_settings()
    now = now or tz_now()
    max_defs = _clamp(max_definitions, 1, 200, int(settings.api_auto_case_max_definitions))
    max_each_value = _clamp(max_each, 1, 10, int(settings.api_auto_case_max_each))
    daily_limit = int(settings.api_auto_case_daily_limit)
    warnings: list[str] = []

    definitions = (
        await db.execute(
            select(ApiDefinition)
            .where(
                ApiDefinition.project_id == project_id,
                ApiDefinition.status == "active",
            )
            .order_by(ApiDefinition.id.asc())
        )
    ).scalars().all()
    case_map = await _load_case_map(db, project_id)

    selected: list[ApiDefinition] = []
    for definition in definitions:
        cases = case_map.get(int(definition.id), [])
        manual = [c for c in cases if not _is_auto_case(c.api_spec)]
        if mode == "missing":
            if cases:
                continue
        else:  # all：只重建没有人工用例的接口
            if manual:
                continue
        selected.append(definition)

    truncated = False
    truncate_reason = None
    if len(selected) > max_defs:
        selected = selected[:max_defs]
        truncated = True
        truncate_reason = "max_definitions"

    budget = daily_limit
    if daily_limit > 0 and not dry_run:
        budget = max(0, daily_limit - await _auto_cases_created_today(db, project_id, now))
        if budget <= 0:
            return _result(
                project_id, mode, dry_run, selected, 0, 0, 0, 0, [],
                True, "daily_limit", started,
                engine=engine, warnings=warnings,
            )

    result = {
        "definitions_selected": len(selected),
        "definitions_generated": 0,
        "cases_created": 0,
        "skipped": 0,
        "errors": [],
    }
    stats = _Stats(errors=result["errors"])

    if dry_run:
        estimated = 0
        for definition in selected:
            drafts = _drafts(
                definition, max_each_value, stats,
                auth_definition=await _auth_for(definition, db, project_id),
            )
            estimated += min(len(drafts), max_each_value)
        if engine == "llm":
            warnings.append("dry_run 不调用 LLM，仅估算规则条数")
        return _result(
            project_id, mode, True, selected, 0, len(selected), 0,
            estimated, result["errors"], False, None, started,
            engine=engine, warnings=warnings,
        )

    for definition in selected:
        auth_definition = await _auth_for(definition, db, project_id)
        drafts = _drafts(definition, max_each_value, stats, auth_definition=auth_definition)
        if engine == "llm":
            extras, notes = await _llm_extra_cases(db, definition, drafts, warnings)
            if extras:
                drafts = (extras + drafts)[:max_each_value]
        if not drafts:
            result["skipped"] += 1
            continue
        if mode == "all":
            auto_ids = [
                c.id
                for c in case_map.get(int(definition.id), [])
                if _is_auto_case(c.api_spec)
            ]
            if auto_ids:
                await db.execute(delete(TestCase).where(TestCase.id.in_(auto_ids)))

        created = 0
        for draft in drafts:
            if budget <= 0:
                truncated = True
                truncate_reason = "daily_limit"
                break
            try:
                case = await _build_case(
                    db,
                    definition,
                    draft,
                    trigger_id=None,
                    now=now,
                    auto_source=auto_source,
                )
                db.add(case)
                await db.flush()
                created += 1
                budget -= 1
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "063 自动用例写入失败 definition=%s: %s", definition.id, exc
                )
                result["errors"].append(f"definition {definition.id}: {exc}")
        if created:
            definition.auto_case_generated_at = now
            result["definitions_generated"] += 1
            result["cases_created"] += created
        else:
            result["skipped"] += 1
        if budget <= 0 and truncated:
            break

    await db.flush()
    return _result(
        project_id, mode, False, selected,
        result["definitions_generated"], result["definitions_selected"],
        result["cases_created"], 0, result["errors"],
        truncated, truncate_reason, started,
        engine=engine, warnings=warnings,
    )


class _Stats:
    def __init__(self, *, errors: list[str]):
        self.errors = errors


def _clamp(value, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


async def _llm_extra_cases(
    db: AsyncSession,
    definition: ApiDefinition,
    drafts: list[dict],
    warnings: list[str],
) -> tuple[list[dict], list[str]]:
    try:
        from app.gen.api.llm_cases import enhance_cases_with_llm

        payload = {
            "name": definition.name,
            "method": definition.method,
            "path": definition.path,
            "summary": definition.summary,
            "description": getattr(definition, "description", "") or "",
            "request_schema": definition.request_schema or {},
            "response_schema": definition.response_schema or {},
        }
        extras, notes = await enhance_cases_with_llm(
            db,
            payload,
            [{"name": d.get("name"), "notes": d.get("notes") or []} for d in drafts],
            {"boundary": True, "type_error": True, "auth_fail": True, "strong_assertions": True},
        )
        if notes:
            warnings.extend(f"definition {definition.id}: {n}" for n in notes[:3])
        return extras, notes
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM 批量生成失败 definition=%s: %s", definition.id, exc)
        warnings.append(f"definition {definition.id}: LLM 增强失败: {exc}")
        return [], [str(exc)]


async def _auth_for(definition: ApiDefinition, db: AsyncSession, project_id: int):
    if not needs_auth({"request_schema": definition.request_schema or {}}):
        return None
    return await find_login_definition(db, int(project_id))


def _drafts(definition, max_each, stats, *, auth_definition):
    return _generate_drafts(
        definition, max_each, stats, auth_definition=auth_definition
    )


def _result(
    project_id, mode, dry_run, selected, generated, selected_count,
    created, estimated, errors, truncated, truncate_reason, started,
    *, engine: str = "rules", warnings: list[str] | None = None,
) -> dict:
    return {
        "project_id": project_id,
        "mode": mode,
        "dry_run": dry_run,
        "definitions_selected": selected_count,
        "definitions_generated": generated,
        "cases_created": created,
        "estimated_cases": estimated,
        "skipped": max(0, selected_count - generated) if not dry_run else 0,
        "errors": errors[:20],
        "truncated": truncated,
        "truncate_reason": truncate_reason,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "engine": engine,
        "warnings": (warnings or [])[:10],
    }
