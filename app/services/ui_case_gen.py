"""064：按页面生成 UI 用例、真值校验、预览与导入。"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import asdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.gen.models import FunctionalPoint, TestCase
from app.models.testcase import TestCase as TestCaseModel
from app.models.ui_page import UiGenerationSession, UiPage, UiPageCaseLink

logger = logging.getLogger(__name__)

INTERACTION_ACTIONS = {
    "click", "input", "fill", "select", "hover", "press", "check", "uncheck",
    "dblclick", "rightclick", "upload", "drag", "scroll",
}
ASSERT_ACTIONS = {a for a in ("assert_text", "assert_visible", "assert_value", "assert_url", "assert_count")}


def _norm(value: str) -> str:
    return re.sub(r"[\s【】\[\]（）()\"'`]+", "", (value or "").lower())


def _name_matches(target: str, inventory: set[str]) -> bool:
    t = _norm(target)
    if not t:
        return False
    for name in inventory:
        n = _norm(name)
        if not n:
            continue
        if t == n or (len(n) >= 2 and n in t) or (len(t) >= 2 and t in n):
            return True
    return False


def _step_dicts(tc: TestCase) -> list[dict]:
    return [s for s in (tc.structured_steps or []) if isinstance(s, dict)]


def validate_ui_cases(cases: list[TestCase], page: UiPage) -> tuple[list[TestCase], list[str]]:
    """只保留 target_name 均来自页面清单、goto 指向该页的用例。"""
    inventory = {
        str(e.get("name") or "")
        for e in (page.elements or [])
        if isinstance(e, dict) and e.get("name")
    }
    route = (page.route or "/").rstrip("/") or "/"
    ok: list[TestCase] = []
    warnings: list[str] = []
    for tc in cases:
        steps = _step_dicts(tc)
        if not steps:
            warnings.append(f"{tc.test_case_id} {tc.title}: 无结构化步骤，已丢弃")
            continue
        bad = ""
        for step in steps:
            action = str(step.get("action") or "").lower()
            target = str(step.get("target_name") or step.get("target") or "")
            value = str(step.get("value") or "")
            if action in ("goto", "navigate"):
                blob = f"{target} {value}"
                if route not in blob:
                    bad = f"goto 未指向页面 {route}"
                    break
                continue
            if action in ASSERT_ACTIONS or action in ("wait", "screenshot", "end"):
                continue
            if action in INTERACTION_ACTIONS and not _name_matches(target, inventory):
                bad = f"控件「{target}」不在页面清单"
                break
        if bad:
            warnings.append(f"{tc.test_case_id} {tc.title}: {bad}，已丢弃")
            continue
        ok.append(tc)
    return ok, warnings


def _page_prompt(page: UiPage, base_url: str) -> str:
    route = page.route or "/"
    url = base_url.rstrip("/") + ("" if route == "/" else route)
    lines = [
        f"页面：{page.name or route}",
        f"路由：{route}",
        f"完整地址：{url}",
        f"页面标题：{page.page_title or page.name or route}",
        "交互控件（只能使用以下控件）：",
    ]
    elements = [e for e in (page.elements or []) if isinstance(e, dict) and e.get("name")]
    if not elements:
        elements = [{"role": "link", "name": page.name or page.route}]
    for e in elements[:120]:
        lines.append(f"- {e.get('role') or 'control'} | {e.get('name')}")
    lines.append("要求：只覆盖主路径/空态/表单校验；每页最多 2 条；不要编造控件和接口。")
    return "\n".join(lines)


async def _generate_for_page(page: UiPage, base_url: str, max_per_page: int) -> tuple[list[TestCase], list[str]]:
    from app.gen.feature_extractor import generate_test_cases_for_fps

    prompt = _page_prompt(page, base_url)
    fp = FunctionalPoint(
        id=1,
        session_id=f"ui-{page.id}",
        module=page.name or "UI页面",
        name=f"{page.name or page.route} 页面验证",
        description=prompt,
        category="UI",
    )
    project_desc = (
        "这是从页面清单生成的 UI 冒烟测试。必须使用给定完整地址打开页面；"
        "只操作清单中的控件；预期结果只写页面可见结果。\n\n" + prompt
    )
    result = await generate_test_cases_for_fps(
        [fp],
        project_desc,
        min_tcs_per_item=1,
        page_inventory="\n".join(
            f"{e.get('role')} | {e.get('name')}"
            for e in (page.elements or [])
            if isinstance(e, dict) and e.get("name")
        ),
    )
    cases = list(result.get("test_cases") or [])[: max(1, int(max_per_page or 2))]
    return cases, list(result.get("warnings") or [])


def serialize_case(tc: TestCase, page_id: int) -> dict:
    return {
        # 同一会话跨页面可能都从 TC-001 开始，带页面前缀保证唯一
        "gen_case_id": f"p{page_id}-{tc.test_case_id}",
        "page_id": page_id,
        "title": tc.title,
        "preconditions": tc.preconditions,
        "test_steps": tc.test_steps,
        "expected_result": tc.expected_result,
        "priority": tc.priority,
        "structured_steps": tc.structured_steps or [],
    }


def deserialize_case(data: dict) -> TestCase:
    return TestCase(
        test_case_id=str(data.get("gen_case_id") or ""),
        module="",
        title=str(data.get("title") or ""),
        preconditions=str(data.get("preconditions") or ""),
        test_steps=str(data.get("test_steps") or ""),
        expected_result=str(data.get("expected_result") or ""),
        priority=str(data.get("priority") or "中"),
        structured_steps=list(data.get("structured_steps") or []),
    )


async def generate_for_pages(
    db: AsyncSession,
    *,
    project_id: int,
    environment_id: int | None,
    pages: list[UiPage],
    requirement: str = "",
    max_per_page: int = 2,
    user_id: int | None = None,
) -> dict:
    from app.crud.environment import get_environment
    from app.crud.project import get_project

    project = await get_project(db, project_id)
    base_url = ""
    if environment_id:
        env = await get_environment(db, environment_id)
        if env and int(env.project_id) == int(project_id):
            base_url = (env.base_url or "").strip()
    if not base_url:
        base_url = ((getattr(project, "base_url", None) or "") if project else "").strip()
    if not base_url:
        raise ValueError("环境/项目未配置 base_url，无法生成")

    all_cases: list[dict] = []
    warnings: list[str] = []
    for page in pages:
        try:
            cases, warns = await _generate_for_page(page, base_url, max_per_page)
        except Exception as exc:  # noqa: BLE001
            logger.exception("UI 用例生成失败 page=%s", page.id)
            warnings.append(f"{page.route}: 生成失败 {str(exc)[:150]}")
            continue
        warnings.extend(warns)
        valid, vw = validate_ui_cases(cases, page)
        warnings.extend(vw)
        for tc in valid:
            for step in (tc.structured_steps or []):
                if str(step.get("action") or "") == "goto":
                    step["target_name"] = str(page.name or page.route)
            all_cases.append(serialize_case(tc, int(page.id)))

    session_id = uuid.uuid4().hex
    db.add(
        UiGenerationSession(
            id=session_id,
            project_id=int(project_id),
            environment_id=environment_id,
            page_ids=[int(p.id) for p in pages],
            status="completed",
            cases=all_cases,
            warnings=warnings[:200],
            created_by=user_id,
        )
    )
    await db.commit()
    return {"session_id": session_id, "cases": all_cases, "warnings": warnings}


async def import_generated(
    db: AsyncSession,
    *,
    session: UiGenerationSession,
    selected_ids: list[str] | None,
    module_id: int | None = None,
) -> dict:
    from app.gen.adapter import import_test_cases

    data = list(session.cases or [])
    selected = set(selected_ids or [])
    chosen = [c for c in data if not selected or c.get("gen_case_id") in selected]
    gen_cases = [deserialize_case(c) for c in chosen]
    created, skipped = await import_test_cases(
        db,
        int(session.project_id),
        gen_cases,
        selected_ids=None,
        parent_module_id=module_id,
        case_kind="ui",
    )
    title_to_id = {str(c.name): int(c.id) for c in created}
    titles = {str(c.get("title") or "") for c in chosen if c.get("title")}
    if titles:
        rows = (
            await db.execute(
                select(TestCaseModel.id, TestCaseModel.name).where(
                    TestCaseModel.project_id == int(session.project_id),
                    TestCaseModel.name.in_(titles),
                )
            )
        ).all()
        # 已存在而本次 skip 的用例也要建立页面关联
        for cid, name in rows:
            title_to_id[str(name)] = int(cid)
    by_page: dict[int, list[int]] = {}
    for c in chosen:
        cid = title_to_id.get(str(c.get("title") or ""))
        if cid:
            by_page.setdefault(int(c.get("page_id") or 0), []).append(cid)
    for page_id, case_ids in by_page.items():
        if not page_id:
            continue
        existing = set(
            (
                await db.execute(
                    select(UiPageCaseLink.case_id).where(
                        UiPageCaseLink.page_id == page_id,
                        UiPageCaseLink.case_id.in_(case_ids),
                    )
                )
            ).scalars().all()
        )
        for cid in case_ids:
            if cid not in existing:
                db.add(UiPageCaseLink(page_id=page_id, case_id=cid, source="generated"))
    await db.commit()
    return {
        "imported_count": len(created),
        "skipped_count": skipped,
        "test_case_ids": [int(c.id) for c in created],
    }


async def coverage(db: AsyncSession, project_id: int) -> dict:
    pages = (
        await db.execute(select(UiPage).where(UiPage.project_id == int(project_id)))
    ).scalars().all()
    links = (
        await db.execute(
            select(UiPageCaseLink.page_id)
            .join(UiPage, UiPage.id == UiPageCaseLink.page_id)
            .where(UiPage.project_id == int(project_id))
        )
    ).scalars().all()
    linked = set(int(x) for x in links)
    active = [p for p in pages if p.status == "active"]
    crawled = [p for p in active if p.elements]
    return {
        "pages": len(pages),
        "active_pages": len(active),
        "crawled": len(crawled),
        "linked_cases": len(linked),
        "uncovered_pages": len([p for p in active if p.id not in linked]),
    }
