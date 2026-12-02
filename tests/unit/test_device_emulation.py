"""076：移动设备仿真。"""

from __future__ import annotations

import pytest

from core.device_emulation import apply_device_profile, normalize_profile

pytestmark = pytest.mark.unit


class _Mgr:
    def __init__(self):
        self.calls = []

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        return {"success": True}


def test_normalize_preset_and_ranges():
    norm = normalize_profile({"preset": "iphone_15"})
    assert norm["viewport_width"] == 393 and norm["is_mobile"] is True
    assert normalize_profile({"viewport_width": 800, "viewport_height": 600})["viewport_width"] == 800
    with pytest.raises(ValueError):
        normalize_profile({"preset": "no_such_device"})
    with pytest.raises(ValueError):
        normalize_profile({"viewport_width": 10})


@pytest.mark.asyncio
async def test_apply_resize_and_cdp():
    mgr = _Mgr()
    assert await apply_device_profile(mgr, {"preset": "pixel_7"}) is True
    names = [c[0] for c in mgr.calls]
    assert names == ["browser_resize", "browser_run_code_unsafe"]
    assert "setDeviceMetricsOverride" in mgr.calls[1][1]["code"]


@pytest.mark.asyncio
async def test_same_profile_skips_second_apply():
    mgr = _Mgr()
    await apply_device_profile(mgr, {"preset": "galaxy_s9"})
    n = len(mgr.calls)
    await apply_device_profile(mgr, {"preset": "galaxy_s9"})
    assert len(mgr.calls) == n
