"""064：登录后多页面采集（标题 / 控件 / 截图）。"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from urllib.parse import urljoin

from sqlalchemy.ext.asyncio import AsyncSession

from app.gen.page_inventory import (
    INIT_SCRIPT_TIMEOUT_S,
    _collect_rows,
    _format_inventory,
    _load_compiled_fn,
    _normalize_cookies,
)
from app.models.ui_page import UiPage
from app.tz import now as tz_now

logger = logging.getLogger(__name__)

MAX_PAGES = 30
PER_PAGE_TIMEOUT_S = 15
TOTAL_TIMEOUT_S = 180
SHOT_ROOT = Path("data/ui_pages")


def _page_url(base_url: str, route: str) -> str:
    base = base_url if base_url.endswith("/") else base_url + "/"
    if route in ("", "/"):
        return base_url
    return urljoin(base, route.lstrip("/"))


async def _capture_one(context, page_row: UiPage, url: str) -> dict:
    page = await context.new_page()
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=15000)
        await page.wait_for_timeout(600)
        title = (await page.title()) or ""
        rows = await _collect_rows(page)
        shot = SHOT_ROOT / str(page_row.project_id) / f"page_{page_row.id}.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        shot_error = None
        try:
            await page.screenshot(path=str(shot), full_page=False)
        except Exception as exc:  # noqa: BLE001
            shot_error = str(exc)[:120]
        elements = [
            {"role": str(r.get("role") or ""), "name": str(r.get("name") or "")}
            for r in rows
            if isinstance(r, dict) and r.get("name")
        ][:120]
        return {
            "ok": True,
            "title": title,
            "final_url": page.url,
            "elements": elements,
            "inventory_text": _format_inventory(elements),
            "screenshot_path": str(shot) if shot_error is None else None,
            "screenshot_error": shot_error,
        }
    finally:
        await page.close()


async def capture_pages(
    db: AsyncSession,
    *,
    project_id: int,
    environment_id: int,
    pages: list[UiPage],
) -> dict:
    from app.crud.environment import get_environment
    from app.crud.project import get_project
    from app.crud.testcase import get_init_test_cases

    warnings: list[str] = []
    env = await get_environment(db, environment_id)
    if not env or int(env.project_id) != int(project_id):
        return {"captured": 0, "failed": 0, "warnings": ["环境不存在或不属于当前项目"], "items": []}
    base_url = (env.base_url or "").strip()
    if not base_url:
        project = await get_project(db, project_id)
        base_url = ((getattr(project, "base_url", None) or "") if project else "").strip()
    if not base_url:
        return {"captured": 0, "failed": 0, "warnings": ["未配置环境/项目 base_url"], "items": []}

    cookies, cw = _normalize_cookies(
        list(env.cookies or []) if isinstance(env.cookies, list) else [], base_url
    )
    warnings.extend(cw)
    inits = await get_init_test_cases(db, project_id, case_kind="ui")
    compiled_inits = [tc for tc in inits if (getattr(tc, "compiled_script", None) or "").strip()]

    from playwright.async_api import async_playwright

    items: list[dict] = []
    started = time.monotonic()
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            context = await browser.new_context()
            logged_in = False
            if cookies:
                try:
                    await context.add_cookies(cookies)
                    warm = await context.new_page()
                    await warm.goto(base_url, wait_until="domcontentloaded", timeout=60000)
                    await warm.wait_for_timeout(2000)
                    logged_in = "/login" not in warm.url
                    if not logged_in:
                        warnings.append("cookies 注入后仍跳转登录页，请检查 cookies 或改用固化 init 用例")
                    await warm.close()
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"cookies 注入失败: {str(exc)[:120]}")
            if not logged_in and compiled_inits:
                warm = await context.new_page()
                try:
                    for tc in compiled_inits:
                        try:
                            fn = _load_compiled_fn((tc.compiled_script or "").strip(), int(tc.id))
                            await asyncio.wait_for(fn(warm), timeout=INIT_SCRIPT_TIMEOUT_S)
                            logged_in = True
                            break
                        except Exception as exc:  # noqa: BLE001
                            warnings.append(f"init 用例 {tc.id} 失败: {str(exc)[:100]}")
                finally:
                    await warm.close()
            if not logged_in:
                warnings.append("无可用 cookies / 固化 init，采集结果可能未登录")

            for page_row in pages[:MAX_PAGES]:
                if time.monotonic() - started > TOTAL_TIMEOUT_S:
                    warnings.append(f"总时长超过 {TOTAL_TIMEOUT_S}s，剩余页面未采集")
                    break
                if (page_row.status or "") == "dynamic":
                    items.append({"page_id": page_row.id, "ok": False, "error": "动态路由跳过"})
                    continue
                url = _page_url(base_url, page_row.route)
                try:
                    result = await asyncio.wait_for(
                        _capture_one(context, page_row, url), timeout=PER_PAGE_TIMEOUT_S
                    )
                except asyncio.TimeoutError:
                    items.append({"page_id": page_row.id, "ok": False, "error": "采集超时"})
                    continue
                except Exception as exc:  # noqa: BLE001
                    items.append({"page_id": page_row.id, "ok": False, "error": str(exc)[:200]})
                    continue

                page_row.page_title = (result.get("title") or "")[:300]
                page_row.elements = result.get("elements") or []
                page_row.screenshot_path = result.get("screenshot_path")
                page_row.last_crawled_at = tz_now()
                if page_row.status == "failed":
                    page_row.status = "active"
                items.append(
                    {
                        "page_id": page_row.id,
                        "route": page_row.route,
                        "ok": True,
                        "title": page_row.page_title,
                        "elements_count": len(page_row.elements or []),
                        "screenshot_path": page_row.screenshot_path,
                    }
                )
        finally:
            await browser.close()

    await db.commit()
    captured = sum(1 for i in items if i.get("ok"))
    return {
        "captured": captured,
        "failed": len(items) - captured,
        "warnings": warnings,
        "items": items,
    }
