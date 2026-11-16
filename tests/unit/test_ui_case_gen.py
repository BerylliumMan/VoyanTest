"""064：UI 生成真值校验。"""

from __future__ import annotations

from app.gen.models import TestCase
from app.models.ui_page import UiPage
from app.services.ui_case_gen import serialize_case, validate_ui_cases


def _page() -> UiPage:
    return UiPage(
        id=1,
        project_id=47,
        route="/users",
        name="用户管理",
        status="active",
        elements=[
            {"role": "button", "name": "新建"},
            {"role": "textbox", "name": "用户名"},
            {"role": "link", "name": "详情"},
        ],
    )


def _tc(steps: list[dict], title: str = "case") -> TestCase:
    return TestCase(
        test_case_id="TC-1",
        title=title,
        test_steps="1. x",
        expected_result="ok",
        structured_steps=steps,
    )


def test_valid_case_keeps() -> None:
    tc = _tc([
        {"action": "goto", "target_name": "用户管理", "value": "http://x/users"},
        {"action": "click", "target_name": "新建"},
        {"action": "assert_visible", "target_name": "新建"},
    ])
    ok, warnings = validate_ui_cases([tc], _page())
    assert len(ok) == 1
    assert warnings == []


def test_invented_control_dropped() -> None:
    tc = _tc([
        {"action": "goto", "target_name": "用户管理", "value": "http://x/users"},
        {"action": "click", "target_name": "删除用户"},
    ])
    ok, warnings = validate_ui_cases([tc], _page())
    assert ok == []
    assert any("不在页面清单" in w for w in warnings)


def test_wrong_goto_dropped() -> None:
    tc = _tc([{"action": "goto", "target_name": "订单", "value": "http://x/orders"}])
    ok, warnings = validate_ui_cases([tc], _page())
    assert ok == []
    assert any("goto" in w for w in warnings)


def test_bracketed_name_matches() -> None:
    tc = _tc([
        {"action": "goto", "target_name": "用户管理", "value": "http://x/users"},
        {"action": "input", "target_name": "【用户名】", "value": "alice"},
    ])
    ok, _ = validate_ui_cases([tc], _page())
    assert len(ok) == 1


def test_no_structured_dropped() -> None:
    tc = _tc([])
    ok, warnings = validate_ui_cases([tc], _page())
    assert ok == []
    assert any("无结构化步骤" in w for w in warnings)


def test_serialize_case_id_is_page_scoped() -> None:
    data = serialize_case(_tc([]), 3)
    assert data["gen_case_id"] == "p3-TC-1"
