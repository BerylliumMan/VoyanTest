"""065/066：变更文件 → UI 页面/用例匹配与选跑（规则 + LLM 兜底）。"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.testcase import TestCase
from app.models.ui_page import UiPage, UiPageCaseLink

logger = logging.getLogger(__name__)

_EXTENSIONS = (".tsx", ".ts", ".jsx", ".js", ".vue", ".mjs")

_IMPACT_PROMPT = """你是前端测试影响分析专家。根据变更文件与页面清单，判断哪些页面可能受影响。
只输出 JSON 数组，每项 {"page_id":整数,"confidence":0到1,"reason":"简短理由"}。
只能使用清单中存在的 page_id；不确定就不要返回；不要输出解释或 markdown。"""


def _norm_key(path: str) -> str:
    value = (path or "").strip().replace("\\", "/").lower()
    value = value.lstrip("./")
    while value.startswith("src/"):
        value = value[4:]
    for ext in _EXTENSIONS:
        if value.endswith(ext):
            value = value[: -len(ext)]
            break
    return value.rstrip("/")


def page_matches_file(component_path: str, changed_file: str) -> bool:
    page = _norm_key(component_path)
    changed = _norm_key(changed_file)
    if not page or not changed:
        return False
    return (
        changed == page
        or changed.endswith("/" + page)
        or page.endswith("/" + changed)
    )


async def _cases_for_pages(db: AsyncSession, page_ids: list[int]) -> list[dict]:
    if not page_ids:
        return []
    links = (
        await db.execute(
            select(UiPageCaseLink, TestCase)
            .join(TestCase, TestCase.id == UiPageCaseLink.case_id)
            .where(UiPageCaseLink.page_id.in_(page_ids), TestCase.status == "active")
        )
    ).all()
    cases, seen = [], set()
    for link, case in links:
        if case.id in seen:
            continue
        seen.add(case.id)
        cases.append({
            "case_id": case.id,
            "name": case.name,
            "case_kind": case.case_kind,
            "page_id": link.page_id,
        })
    return cases


async def suggest_pages_llm(
    db: AsyncSession, pages: list[UiPage], unmatched: list[str], *, project_id: int
) -> dict:
    """LLM 兜底建议；失败返回 used=False，不影响规则结果。"""
    settings = get_settings()
    empty = {"used": False, "pages": [], "case_ids": [], "warnings": []}
    if not unmatched or not getattr(settings, "llm_enhance_enabled", True):
        return empty
    from app.services.llm_json import LLMUnavailable, call_json

    inventory = []
    for page in pages:
        elements = page.elements if isinstance(page.elements, list) else []
        names = [
            str(e.get("name") or e.get("text") or "").strip()
            for e in elements
            if isinstance(e, dict)
        ]
        inventory.append({
            "page_id": page.id,
            "route": page.route,
            "name": page.name,
            "component_path": page.component_path,
            "page_title": page.page_title,
            "controls": [n for n in names if n][:12],
        })
    payload = {
        "project_id": project_id,
        "changed_files": unmatched[:50],
        "pages": inventory[:100],
    }
    try:
        data = await call_json(_IMPACT_PROMPT, payload)
    except LLMUnavailable as exc:
        logger.warning("变更选跑 LLM 兜底失败：%s", exc)
        return {**empty, "warnings": [f"LLM 建议不可用：{exc}"]}

    by_id = {p.id: p for p in pages}
    out, case_ids = [], []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            pid = int(item.get("page_id"))
            confidence = max(0.0, min(1.0, float(item.get("confidence", 0))))
        except (TypeError, ValueError):
            continue
        page = by_id.get(pid)
        if page is None or any(x["page_id"] == pid for x in out):
            continue
        out.append({
            "page_id": pid,
            "route": page.route,
            "name": page.name,
            "component_path": page.component_path,
            "confidence": round(confidence, 3),
            "reason": str(item.get("reason") or "")[:200],
        })
        if len(out) >= settings.impact_llm_max_pages:
            break
    if out:
        case_ids = [c["case_id"] for c in await _cases_for_pages(db, [x["page_id"] for x in out])]
    return {"used": True, "pages": out, "case_ids": case_ids, "warnings": []}


async def preview_impact(
    db: AsyncSession,
    project_id: int,
    changed_files: list[str],
    *,
    use_llm: bool = True,
) -> dict:
    files = [f for f in (changed_files or []) if str(f).strip()]
    pages = (
        await db.execute(
            select(UiPage).where(
                UiPage.project_id == project_id, UiPage.status == "active"
            )
        )
    ).scalars().all()

    matched_pages, unmatched = [], []
    for changed in files:
        hits = [p for p in pages if page_matches_file(p.component_path or "", changed)]
        if not hits:
            unmatched.append(changed)
        for page in hits:
            item = next((x for x in matched_pages if x["page_id"] == page.id), None)
            if item is None:
                item = {
                    "page_id": page.id,
                    "route": page.route,
                    "name": page.name,
                    "component_path": page.component_path,
                    "matched_files": [],
                }
                matched_pages.append(item)
            item["matched_files"].append(changed)

    cases = await _cases_for_pages(db, [p["page_id"] for p in matched_pages])
    llm = {"used": False, "pages": [], "case_ids": [], "warnings": []}
    if use_llm and unmatched:
        llm = await suggest_pages_llm(db, list(pages), unmatched, project_id=project_id)

    return {
        "project_id": project_id,
        "changed_files": files,
        "pages": matched_pages,
        "cases": cases,
        "case_ids": [c["case_id"] for c in cases],
        "unmatched": unmatched,
        "llm": llm,
    }


async def _spawn_run(case_ids: list[int], project_id: int, batch_id: int,
                     environment_id: int | None, user_id: int | None) -> None:
    from core.runner._orchestrator import run_batch_test_cases

    try:
        await run_batch_test_cases(
            case_ids,
            project_id,
            batch_id=batch_id,
            environment_id=environment_id,
            triggered_by=str(user_id) if user_id else "ui_impact",
            owner_id=user_id,
        )
    finally:
        # 093：批次收尾（汇总/自愈/通知/轮次回填）
        try:
            from app.services.notifications import notify_batch_completed

            await notify_batch_completed(batch_id, user_id, max_wait_seconds=1)
        except Exception:  # noqa: BLE001
            logger.warning("变更选跑批次收尾失败 batch=%s", batch_id, exc_info=True)


async def run_impact(
    db: AsyncSession,
    *,
    project_id: int,
    changed_files: list[str],
    environment_id: int | None = None,
    user_id: int | None = None,
    include_llm: bool = False,
    llm_min_confidence: float | None = None,
) -> dict:
    preview = await preview_impact(db, project_id, changed_files, use_llm=include_llm)
    case_ids = list(preview["case_ids"])
    llm_used = False
    if include_llm:
        threshold = (
            llm_min_confidence
            if llm_min_confidence is not None
            else get_settings().impact_llm_min_confidence
        )
        extra_pages = [
            p["page_id"] for p in preview["llm"]["pages"]
            if p.get("confidence", 0) >= threshold
        ]
        extra_cases = await _cases_for_pages(db, extra_pages)
        for case in extra_cases:
            if case["case_id"] not in case_ids:
                case_ids.append(case["case_id"])
        llm_used = bool(extra_pages)
    if not case_ids:
        raise ValueError("变更文件未匹配到可执行用例")

    from app.crud.run import create_run_batch
    from app.services.admission import ensure_batch_admission

    await ensure_batch_admission(db, case_ids, project_id=project_id)
    batch = await create_run_batch(
        db,
        project_id,
        name=f"变更选跑 · {len(case_ids)} 条",
        total_cases=len(case_ids),
        triggered_by=str(user_id) if user_id else "ui_impact",
        source="ui_impact",
    )
    await db.commit()

    task = asyncio.create_task(
        _spawn_run(case_ids, project_id, batch.id, environment_id, user_id)
    )
    logger.info("变更选跑批次=%s 用例=%s（LLM=%s）", batch.id, len(case_ids), llm_used)
    task.add_done_callback(
        lambda t: t.exception() and logger.error("变更选跑任务失败", exc_info=t.exception())
    )
    return {
        "batch_id": batch.id,
        "case_ids": case_ids,
        "pages": preview["pages"],
        "unmatched": preview["unmatched"],
        "llm_used": llm_used,
    }
