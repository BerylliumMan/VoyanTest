"""074：批次级网络模拟（离线 / 延迟 / Mock）。

Playwright MCP 已启用 `--caps=network`，可用工具：
- browser_network_state_set  offline/online
- browser_route             按 URL pattern 返回固定响应
- browser_unroute           清理路由
- browser_run_code_unsafe   安装 catch-all 延迟路由

档位按批次配置，每条 UI 用例执行前幂等应用（档位相同不重复），
用例没有档位时清理上一条遗留设置，避免影响后续普通执行。
"""
from __future__ import annotations

import json
import logging

logger = logging.getLogger(__name__)

MAX_ROUTES = 20
MAX_LATENCY_MS = 10_000
_PROFILE_ATTR = "_vt_network_profile"


def normalize_profile(profile: dict | None) -> dict | None:
    """校验并归一化网络档位；返回 None 表示不启用。非法输入抛 ValueError。"""
    if profile is None or profile == {}:
        return None
    if not isinstance(profile, dict):
        raise ValueError("network_profile 必须是对象")
    offline = bool(profile.get("offline") or False)
    try:
        latency_ms = int(profile.get("latency_ms") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("network_profile.latency_ms 必须是整数") from exc
    if latency_ms < 0 or latency_ms > MAX_LATENCY_MS:
        raise ValueError(f"network_profile.latency_ms 必须在 0–{MAX_LATENCY_MS}")
    raw_routes = profile.get("routes") or []
    if not isinstance(raw_routes, list):
        raise ValueError("network_profile.routes 必须是数组")
    if len(raw_routes) > MAX_ROUTES:
        raise ValueError(f"network_profile.routes 最多 {MAX_ROUTES} 条")
    routes: list[dict] = []
    for item in raw_routes:
        if not isinstance(item, dict):
            raise ValueError("network_profile.routes 每项必须是对象")
        pattern = str(item.get("pattern") or "").strip()
        if not pattern:
            raise ValueError("network_profile.routes[].pattern 不能为空")
        try:
            status = int(item.get("status") or 200)
        except (TypeError, ValueError) as exc:
            raise ValueError("network_profile.routes[].status 必须是整数") from exc
        if status < 100 or status > 599:
            raise ValueError("network_profile.routes[].status 必须在 100–599")
        route = {"pattern": pattern, "status": status}
        body = item.get("body")
        if body is not None:
            route["body"] = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        if item.get("content_type"):
            route["content_type"] = str(item["content_type"])[:100]
        try:
            delay_ms = int(item.get("delay_ms") or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError("network_profile.routes[].delay_ms 必须是整数") from exc
        if delay_ms < 0 or delay_ms > MAX_LATENCY_MS:
            raise ValueError(f"network_profile.routes[].delay_ms 必须在 0–{MAX_LATENCY_MS}")
        if delay_ms:
            route["delay_ms"] = delay_ms
        headers = item.get("headers")
        if isinstance(headers, list) and headers:
            route["headers"] = [str(h)[:200] for h in headers[:20]]
        routes.append(route)
    normalized = {"offline": offline, "latency_ms": latency_ms, "routes": routes}
    if not offline and not latency_ms and not routes:
        return None
    return normalized


def _canonical(profile: dict | None) -> str:
    return json.dumps(profile or {}, sort_keys=True, ensure_ascii=False)


async def _call(manager, tool_name: str, arguments: dict) -> dict:
    try:
        result = await manager.call_tool(tool_name, arguments)
        if isinstance(result, dict) and result.get("success") is False:
            logger.warning("网络档位工具 %s 失败: %s", tool_name, result.get("error"))
        return result if isinstance(result, dict) else {}
    except Exception as exc:  # noqa: BLE001 - 网络档位失败不阻断用例
        logger.warning("网络档位工具 %s 异常: %s", tool_name, exc)
        return {"success": False, "error": str(exc)}


def _latency_code(latency_ms: int) -> str:
    return (
        "async (page) => {"
        "  await page.route('**/*', async (route) => {"
        f"    await new Promise((r) => setTimeout(r, {int(latency_ms)}));"
        "    await route.continue();"
        "  });"
        "  return true;"
        "}"
    )


async def reset_profile(manager) -> None:
    """清理当前 manager 上的网络档位（幂等）。"""
    if manager is None:
        return
    if not getattr(manager, _PROFILE_ATTR, None):
        return
    await _call(manager, "browser_unroute", {})
    await _call(manager, "browser_network_state_set", {"state": "online"})
    try:
        setattr(manager, _PROFILE_ATTR, None)
    except Exception:  # noqa: BLE001
        pass


async def apply_profile(manager, profile: dict | None) -> bool:
    """应用网络档位；profile 为 None 时清理。返回是否实际应用了档位。"""
    from app.config import get_settings

    if not bool(getattr(get_settings(), "network_emulation_enabled", True)):
        return False
    try:
        normalized = normalize_profile(profile)
    except ValueError as exc:
        logger.warning("network_profile 非法，忽略: %s", exc)
        return False
    if normalized is None:
        await reset_profile(manager)
        return False
    if manager is None:
        return False

    # 先清理旧档位（包括延迟/route），再按新档位重建
    await _call(manager, "browser_unroute", {})
    await _call(
        manager,
        "browser_network_state_set",
        {"state": "offline" if normalized["offline"] else "online"},
    )
    if normalized["offline"]:
        setattr(manager, _PROFILE_ATTR, _canonical(normalized))
        return True

    if normalized["latency_ms"]:
        await _call(
            manager,
            "browser_run_code_unsafe",
            {"code": _latency_code(normalized["latency_ms"])},
        )
    for route in normalized["routes"]:
        args: dict = {"pattern": route["pattern"], "status": route["status"]}
        if route.get("body") is not None:
            args["body"] = route["body"]
        if route.get("content_type"):
            args["contentType"] = route["content_type"]
        if route.get("headers"):
            args["headers"] = route["headers"]
        await _call(manager, "browser_route", args)
    setattr(manager, _PROFILE_ATTR, _canonical(normalized))
    logger.info(
        "网络档位已应用: offline=%s latency=%sms routes=%d",
        normalized["offline"], normalized["latency_ms"], len(normalized["routes"]),
    )
    return True


async def apply_or_reset(manager, profile: dict | None) -> bool:
    """每条 UI 用例前调用：档位相同跳过；无档位清理旧设置。"""
    try:
        normalized = normalize_profile(profile)
    except ValueError as exc:
        logger.warning("network_profile 非法，忽略: %s", exc)
        normalized = None
    current = getattr(manager, _PROFILE_ATTR, None) if manager is not None else None
    if normalized is None:
        if current:
            await reset_profile(manager)
        return False
    if current == _canonical(normalized):
        return True
    return await apply_profile(manager, normalized)
