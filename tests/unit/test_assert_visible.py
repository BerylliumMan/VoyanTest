"""057：assert_visible 保留语义并映射元素可见性断言。"""
from core.mcp_args import TOOL_MAP, build_mcp_args
from core.step_intent import structured_to_intent


def test_assert_visible_maps_to_evaluate_with_selector():
    assert TOOL_MAP["assert_visible"] == "browser_evaluate"
    args = build_mcp_args("assert_visible", selector=".badge", element_desc="徽标")
    fn = args["function"]
    assert "querySelector" in fn and ".badge" in fn
    assert "元素不存在" in fn and "元素不可见" in fn


def test_assert_visible_without_selector_uses_text():
    args = build_mcp_args("assert_visible", selector="", element_desc="BASELINE-2026")
    assert "未找到可见元素" in args["function"]
    assert "BASELINE-2026" in args["function"]


def test_structured_to_intent_keeps_assert_visible():
    intent = structured_to_intent({
        "action": "assert_visible", "target_name": "徽标", "selector": ".badge", "value": "徽标",
    })
    assert intent is not None and intent.action == "assert_visible"


def test_structured_to_intent_falls_back_without_locator():
    intent = structured_to_intent({"action": "assert_visible", "target_name": "", "selector": ""})
    assert intent is None or intent.action == "assert_text"


def test_playwright_selector_falls_back_to_text():
    args = build_mcp_args(
        "assert_visible", selector='div:has-text("BASELINE-2026")', element_desc="BASELINE-2026",
    )
    fn = args["function"]
    assert "querySelector(" not in fn
    assert "未找到可见元素" in fn and "BASELINE-2026" in fn
