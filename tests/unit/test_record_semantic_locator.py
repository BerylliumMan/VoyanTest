"""079：录制端语义 locator 固化。"""
from __future__ import annotations

from core.cdp_events_to_steps import events_to_structured_steps
from core.replay_resolve import build_replay_from_step


def _step(**kw):
    st = {"action": "click", "target_name": "保存", "target_role": "button", "selector": "button.save"}
    st.update(kw)
    return {"step_description": "点击【保存】", "expected_result": "", "structured_step": st, **st}


def test_conversion_keeps_semantic_locator():
    loc = 'get_by_role("button", name="保存", exact=True)'
    steps = events_to_structured_steps([
        {"event_type": "click", "selector": "button.save", "text": "保存", "pw_locator": loc},
    ])
    assert steps
    st = steps[0]["structured_step"]
    assert st["action"] == "click"
    assert st["playwright_locator"] == loc


def test_conversion_drops_locator_without_pw():
    steps = events_to_structured_steps([
        {"event_type": "click", "selector": "button.save", "text": "保存"},
    ])
    assert "playwright_locator" not in steps[0]["structured_step"]


def test_replay_uses_recorded_locator():
    loc = 'get_by_role("button", name="保存", exact=True)'
    rp = build_replay_from_step(_step(playwright_locator=loc), action="", selector=None)
    assert rp["strategy"] == "codegen"
    assert rp["playwright_locator"] == loc


def test_replay_ignores_page_prefix_and_ref():
    assert build_replay_from_step(_step(playwright_locator="page.e12"), action="")["strategy"] != "codegen"
    rp = build_replay_from_step(_step(playwright_locator="page." + 'get_by_text("保存")'), action="")
    assert rp["strategy"] == "codegen"
    assert rp["playwright_locator"] == 'get_by_text("保存")'


def test_attach_locators_to_llm_steps():
    from core.cdp_events_to_steps import attach_recorded_locators

    click_loc = 'get_by_role("button", name="保存")'
    fill_loc = 'get_by_placeholder("请输入用户名")'
    steps = [
        {"action": "click", "target_name": "保存", "structured_step": {"action": "click", "target_name": "保存"}},
        {"action": "fill", "target_name": "请输入用户名", "structured_step": {"action": "fill", "target_name": "请输入用户名"}},
        {"action": "click", "target_name": "其他", "structured_step": {"action": "click", "target_name": "其他"}},
    ]
    events = [
        {"event_type": "click", "text": "保存", "pw_locator": click_loc},
        {"event_type": "input", "placeholder": "请输入用户名", "pw_locator": fill_loc},
    ]
    attach_recorded_locators(steps, events)
    assert steps[0]["structured_step"]["playwright_locator"] == click_loc
    assert steps[1]["structured_step"]["playwright_locator"] == fill_loc
    # 没有匹配的多余 click 不应凭空获得 locator（已被顺序回退用尽后跳过）
    assert "playwright_locator" not in steps[2]["structured_step"]


def test_coerce_keeps_playwright_locator():
    from core.step_normalize import coerce_structured_step

    out = coerce_structured_step({
        "action": "click", "target_name": "保存", "target_role": "button",
        "playwright_locator": 'page.get_by_role("button", name="保存")',
    })
    assert out["playwright_locator"] == 'get_by_role("button", name="保存")'


def test_sync_target_name_from_pw_locator():
    from core.cdp_events_to_steps import _sync_target_from_pw

    st = {"action": "fill", "target_name": "请输入用户名",
          "playwright_locator": 'get_by_role("textbox", name="用户名")'}
    _sync_target_from_pw(st)
    assert st["target_name"] == "用户名"
    assert st["target_role"] == "textbox"
