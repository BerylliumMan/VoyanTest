"""075：项目登录态池（capture / list / delete）。"""
from __future__ import annotations

import logging
import time

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db_models
from app.gen.page_inventory import INIT_SCRIPT_TIMEOUT_S, _load_compiled_fn, _normalize_cookies
from app.models.storage_state import StorageState
from app.tz import now as tz_now

logger = logging.getLogger(__name__)


def _summary(row: StorageState) -> dict:
    data = row.data if isinstance(row.data, dict) else {}
    return {
        "id": row.id,
        "project_id": row.project_id,
        "name": row.name,
        "cookies": len(data.get("cookies") or []),
        "origins": len(data.get("origins") or []),
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def list_states(db: AsyncSession, project_id: int) -> list[dict]:
    rows = (await db.execute(
        select(StorageState).where(StorageState.project_id == project_id).order_by(StorageState.id.desc())
    )).scalars().all()
    return [_summary(r) for r in rows]


async def get_state(db: AsyncSession, state_id: int) -> StorageState | None:
    return await db.get(StorageState, state_id)


async def delete_state(db: AsyncSession, state_id: int) -> bool:
    res = await db.execute(delete(StorageState).where(StorageState.id == state_id))
    await db.commit()
    return bool(res.rowcount)


async def _capture_from_environment(db: AsyncSession, project_id: int, environment_id: int) -> dict:
    from app.crud.environment import get_environment
    from app.crud.project import get_project
    from app.crud.testcase import get_init_test_cases
    from playwright.async_api import async_playwright

    env = await get_environment(db, environment_id)
    if not env or int(env.project_id) != int(project_id):
        raise ValueError("环境不存在或不属于当前项目")
    base_url = (env.base_url or "").strip()
    if not base_url:
        project = await get_project(db, project_id)
        base_url = ((getattr(project, "base_url", None) or "") if project else "").strip()
    if not base_url:
        raise ValueError("未配置环境/项目 base_url")
    cookies, _warnings = _normalize_cookies(
        list(env.cookies or []) if isinstance(env.cookies, list) else [], base_url
    )
    inits = [tc for tc in await get_init_test_cases(db, project_id, case_kind="ui") if (getattr(tc, "compiled_script", None) or "").strip()]

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            context = await browser.new_context()
            if cookies:
                await context.add_cookies(cookies)
            page = await context.new_page()
            try:
                await page.goto(base_url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(1500)
                for tc in inits[:3]:
                    try:
                        fn = _load_compiled_fn((tc.compiled_script or "").strip(), int(tc.id))
                        import asyncio

                        await asyncio.wait_for(fn(page), timeout=INIT_SCRIPT_TIMEOUT_S)
                    except Exception:  # noqa: BLE001
                        logger.debug("storage_state init case %s failed", tc.id, exc_info=True)
                await page.wait_for_timeout(800)
                state = await context.storage_state()
            finally:
                await page.close()
        finally:
            await browser.close()
    if not state.get("cookies"):
        raise ValueError("未捕获到 cookies，请检查环境 cookies 或固化登录用例")
    return state


async def capture_state(
    db: AsyncSession,
    *,
    project_id: int,
    name: str,
    environment_id: int | None,
    data: dict | None,
    user_id: int | None,
) -> dict:
    if data:
        state = data
    elif environment_id:
        state = await _capture_from_environment(db, project_id, environment_id)
    else:
        raise ValueError("要么提供 data，要么提供 environment_id 抓取")
    row = StorageState(
        project_id=project_id,
        name=name.strip()[:200] or f"登录态 {int(time.time())}",
        data=state,
        created_by=user_id,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _summary(row)
