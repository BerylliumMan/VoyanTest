"""080 调试会话状态机。"""

import pytest

from core.debug_session import new_session, drop_session


def _sess():
    return new_session(
        case_id=1, case_name="调试用例", project_id=1, user_id=1,
        steps=[{"order": 1, "description": "打开页面", "structured_step": {"action": "goto", "value": "http://x"}, "done": False},
               {"order": 2, "description": "点击", "structured_step": {"action": "click"}, "done": False}],
        base_url="http://x",
    )


@pytest.mark.asyncio
async def test_debug_commands_update_state():
    s = _sess()
    try:
        await s._handle_command({"cmd": "next"})
        assert s.step_mode is True
        await s._handle_command({"cmd": "continue"})
        assert s.step_mode is False and s.paused is False
        await s._handle_command({"cmd": "breakpoint", "step_order": 2})
        assert 2 in s.breakpoints
        await s._handle_command({"cmd": "breakpoint", "step_order": 2, "enabled": False})
        assert 2 not in s.breakpoints
        await s._handle_command({"cmd": "until", "step_order": 2})
        assert s.until_order == 2
        await s._handle_command({"cmd": "pause"})
        assert s.paused is True
    finally:
        drop_session(s.id)


@pytest.mark.asyncio
async def test_debug_stop_flag():
    s = _sess()
    try:
        await s._handle_command({"cmd": "stop"})
        assert s.stop_requested is True
    finally:
        drop_session(s.id)
