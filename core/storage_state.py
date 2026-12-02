"""075：浏览器登录态（storage_state）注入。

storage_state 结构同 Playwright：{"cookies": [...], "origins": [{"origin","localStorage":[...]}]}。
在每条 UI 用例开始前注入：cookies 直接 addCookies；localStorage 通过导航到 origin 后写入。
失败只告警，不阻断用例。
"""
from __future__ import annotations

import json
import logging

logger = logging.getLogger(__name__)


def _code(state: dict) -> str:
    payload = json.dumps(state or {}, ensure_ascii=False)
    return (
        "async (page) => {\n"
        f"  const state = {payload};\n"
        "  const ctx = page.context();\n"
        "  if (Array.isArray(state.cookies) && state.cookies.length) {\n"
        "    await ctx.addCookies(state.cookies);\n"
        "  }\n"
        "  for (const origin of (state.origins || [])) {\n"
        "    if (!origin || !origin.origin || !Array.isArray(origin.localStorage) || !origin.localStorage.length) continue;\n"
        "    try {\n"
        "      await page.goto(origin.origin, { waitUntil: 'domcontentloaded', timeout: 15000 });\n"
        "      await page.evaluate((items) => { for (const it of items) localStorage.setItem(it.name, it.value); }, origin.localStorage);\n"
        "    } catch (e) {}\n"
        "  }\n"
        "  return true;\n"
        "}"
    )


async def apply_storage_state(manager, state: dict | None) -> bool:
    """在用例执行前注入登录态；空状态返回 False。"""
    if manager is None or not state:
        return False
    cookies = state.get("cookies") if isinstance(state, dict) else None
    origins = state.get("origins") if isinstance(state, dict) else None
    if not cookies and not origins:
        return False
    try:
        result = await manager.call_tool("browser_run_code_unsafe", {"code": _code(state)})
        if isinstance(result, dict) and result.get("success") is False:
            logger.warning("注入登录态失败: %s", result.get("error"))
            return False
        logger.info("已注入登录态: cookies=%d origins=%d", len(cookies or []), len(origins or []))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("注入登录态异常: %s", exc)
        return False
