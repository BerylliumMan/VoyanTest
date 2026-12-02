"""076：移动设备仿真档位。

通过 MCP browser_resize + CDP Emulation 在每条 UI 用例开始前调整视口与移动端特征。
失败只告警，不阻断用例。
"""
from __future__ import annotations

import json
import logging

logger = logging.getLogger(__name__)

_PRESETS = {
    "iphone_15": {"viewport_width": 393, "viewport_height": 852, "device_scale_factor": 3, "is_mobile": True, "has_touch": True},
    "iphone_15_landscape": {"viewport_width": 852, "viewport_height": 393, "device_scale_factor": 3, "is_mobile": True, "has_touch": True},
    "pixel_7": {"viewport_width": 412, "viewport_height": 915, "device_scale_factor": 2.625, "is_mobile": True, "has_touch": True},
    "galaxy_s9": {"viewport_width": 360, "viewport_height": 740, "device_scale_factor": 3, "is_mobile": True, "has_touch": True},
    "ipad_mini": {"viewport_width": 768, "viewport_height": 1024, "device_scale_factor": 2, "is_mobile": True, "has_touch": True},
}


def preset(name: str | None) -> dict | None:
    if not name:
        return None
    return dict(_PRESETS.get(name)) or None


def normalize_profile(profile: dict | None) -> dict | None:
    if not profile:
        return None
    if isinstance(profile.get("preset"), str):
        if profile["preset"] not in _PRESETS:
            raise ValueError(f"未知设备预设: {profile['preset']}")
        merged = dict(_PRESETS[profile["preset"]])
        merged.update({k: v for k, v in profile.items() if v is not None})
        profile = merged
    out: dict = {}
    try:
        for key, lo, hi in (
            ("viewport_width", 200, 4000),
            ("viewport_height", 200, 4000),
            ("device_scale_factor", 0.5, 4.0),
        ):
            if profile.get(key) is not None:
                val = float(profile[key])
                if not lo <= val <= hi:
                    raise ValueError(f"{key} 超出范围 {lo}–{hi}")
                out[key] = val
        for key in ("is_mobile", "has_touch"):
            if key in profile and profile[key] is not None:
                out[key] = bool(profile[key])
        ua = profile.get("user_agent")
        if ua is not None:
            out["user_agent"] = str(ua)[:1000]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"设备档位非法: {exc}") from exc
    return out or None


def _code(profile: dict) -> str:
    payload = json.dumps(profile, ensure_ascii=False)
    return (
        "async (page) => {\n"
        f"  const p = {payload};\n"
        "  const cdp = await page.context().newCDPSession(page);\n"
        "  if (p.viewport_width && p.viewport_height) {\n"
        "    await cdp.send('Emulation.setDeviceMetricsOverride', {\n"
        "      width: Math.round(p.viewport_width), height: Math.round(p.viewport_height),\n"
        "      deviceScaleFactor: p.device_scale_factor || 1, mobile: !!p.is_mobile,\n"
        "      screenWidth: Math.round(p.viewport_width), screenHeight: Math.round(p.viewport_height),\n"
        "    });\n"
        "  }\n"
        "  if (p.is_mobile === true) {\n"
        "    await cdp.send('Emulation.setTouchEmulationEnabled', { enabled: !!p.has_touch });\n"
        "  } else if (p.has_touch !== undefined) {\n"
        "    await cdp.send('Emulation.setTouchEmulationEnabled', { enabled: !!p.has_touch });\n"
        "  }\n"
        "  if (p.user_agent) {\n"
        "    await cdp.send('Emulation.setUserAgentOverride', { userAgent: p.user_agent });\n"
        "  }\n"
        "  return true;\n"
        "}"
    )


async def apply_device_profile(manager, profile: dict | None) -> bool:
    if manager is None or not profile:
        return False
    norm = normalize_profile(profile)
    if not norm:
        return False
    if getattr(manager, "_vt_device_profile", None) == json.dumps(norm, sort_keys=True):
        return True
    try:
        w = norm.get("viewport_width")
        h = norm.get("viewport_height")
        if w and h:
            await manager.call_tool("browser_resize", {"width": int(w), "height": int(h)})
        res = await manager.call_tool("browser_run_code_unsafe", {"code": _code(norm)})
        if isinstance(res, dict) and res.get("success") is False:
            logger.warning("设备仿真应用失败: %s", res.get("error"))
            return False
        manager._vt_device_profile = json.dumps(norm, sort_keys=True)
        logger.info("设备仿真已应用: %sx%s mobile=%s", int(w or 0), int(h or 0), norm.get("is_mobile"))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("设备仿真应用异常: %s", exc)
        return False
