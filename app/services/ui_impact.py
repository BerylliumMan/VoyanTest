"""065：变更文件 → UI 页面/用例匹配与选跑。"""

from __future__ import annotations

import asyncio
import logging
import os

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.testcase import TestCase
from app.models.ui_page import UiPage, UiPageCaseLink

logger = logging.getLogger(__name__)

_EXTENSIONS = (".tsx", ".ts", ".jsx", ".js", ".vue", ".mjs")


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


async def preview_impact(
    db: AsyncSession, project_id: int, changed_files: list[str]
) -> dict:
    files = [f for f in (changed_files or []) if str(f).strip()]
    pages = (
        await db.execute(
            select(UiPage).where(
                UiPage.project_id == project_id, UiPage.status == "active"
            )
        )
    ).scalars().all()

    matched_pages = []
    unmatched = []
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

    page_ids = [p["page_id"] for p in matched_pages]
    links = []
    if page_ids:
        links = (
            await db.execute(
                select(UiPageCaseLink, TestCase)
                .join(TestCase, TestCase.id == UiPageCaseLink.case_id)
                .where(
                    UiPageCaseLink.page_id.in_(page_ids),
                    TestCase.status == "active",
                )
            )
        ).all()
    cases = []
    seen = set()
    for link, case in links:
        if case.id in seen:
            continue
        seen.add(case.id)
        cases.append(
            {
                "case_id": case.id,
                "name": case.name,
                "case_kind": case.case_kind,
                "page_id": link.page_id,
            }
        )

    return {
        "project_id": project_id,
        "changed_files": files,
        "pages": matched_pages,
        "cases": cases,
        "case_ids": [c["case_id"] for c in cases],
        "unmatched": unmatched,
    }


async def _spawn_run(case_ids: list[int], project_id: int, batch_id: int,
                     environment_id: int | None, user_id: int | None) -> None:
    from core.runner._orchestrator import run_batch_test_cases

    await run_batch_test_cases(
        case_ids,
        project_id,
        batch_id=batch_id,
        environment_id=environment_id,
        triggered_by=str(user_id) if user_id else "ui_impact",
        owner_id=user_id,
    )


async def run_impact(
    db: AsyncSession,
    *,
    project_id: int,
    changed_files: list[str],
    environment_id: int | None = None,
    user_id: int | None = None,
) -> dict:
    preview = await preview_impact(db, project_id, changed_files)
    case_ids = preview["case_ids"]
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
    logger.info("065 变更选跑批次=%s 用例=%s", batch.id, len(case_ids))
    task.add_done_callback(
        lambda t: t.exception() and logger.error("变更选跑任务失败", exc_info=t.exception())
    )
    return {
        "batch_id": batch.id,
        "case_ids": case_ids,
        "pages": preview["pages"],
        "unmatched": preview["unmatched"],
    }
