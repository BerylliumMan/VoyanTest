"""078 严格唯一元素定位。"""
from __future__ import annotations

import importlib

import pytest

from app.config import get_settings


@pytest.fixture()
def strict_mode(monkeypatch, request):
    value = getattr(request, "param", True)
    monkeypatch.setenv("STRICT_LOCATOR_ENABLED", "true" if value else "false")
    get_settings.cache_clear()
    yield
    monkeypatch.delenv("STRICT_LOCATOR_ENABLED", raising=False)
    get_settings.cache_clear()
from core import compiled_script
from core import script_synthesize
from core import script_templates


@pytest.mark.parametrize("strict_mode", [True], indirect=True)
def test_emit_locator_action_strict_no_first(strict_mode):
    lines = script_templates._emit_locator_action(
        'get_by_role("button", name="保存")', kind="click"
    )
    text = "\n".join(lines)
    assert ".first" not in text
    assert 'page.get_by_role("button", name="保存").click()' in text


@pytest.mark.parametrize("strict_mode", [False], indirect=True)
def test_emit_locator_action_compat_first(strict_mode):
    lines = script_templates._emit_locator_action(
        'get_by_role("button", name="保存")', kind="click"
    )
    assert ".first.click()" in "\n".join(lines)


@pytest.mark.parametrize("strict_mode", [True], indirect=True)
def test_harden_disabled_in_strict(strict_mode):
    script = 'await page.get_by_role("button", name="保存").click()'
    assert script_synthesize.harden_locators_with_first(script) == script


@pytest.mark.parametrize("strict_mode", [False], indirect=True)
def test_harden_applied_in_compat(strict_mode):
    script = 'await page.get_by_role("button", name="保存").click()'
    hardened = script_synthesize.harden_locators_with_first(script)
    assert ".first.click()" in hardened


def test_steps_hash_includes_synth_version(monkeypatch):
    steps = [{"step_order": 1, "description": "打开", "structured_step": {"action": "goto"}}]
    original = compiled_script.steps_content_hash(steps)
    monkeypatch.setattr(compiled_script, "SYNTH_VERSION", "078-test-v2")
    changed = compiled_script.steps_content_hash(steps)
    assert original != changed
    assert changed == compiled_script.steps_content_hash(steps)


def test_translate_strict_error():
    from agent.client_core import translate_compiled_script_error

    msg = translate_compiled_script_error(
        'Locator.click: Error: strict mode violation: get_by_role("button") resolved to 3 elements'
    )
    assert "元素定位不唯一" in msg and "3" in msg

    timeout = translate_compiled_script_error(
        "Timeout 30000ms exceeded.\nwaiting for locator('button.save')"
    )
    assert "未找到可操作元素" in timeout

    assert translate_compiled_script_error("boom") == "boom"


def test_strict_text_fallback_has_no_first(monkeypatch):
    from app.config import get_settings
    from core.script_templates import _emit_click_text

    get_settings.cache_clear()
    monkeypatch.setenv("STRICT_LOCATOR_ENABLED", "true")
    try:
        strict_lines = "\n".join(_emit_click_text("保存", "button"))
        assert ".first" not in strict_lines
    finally:
        get_settings.cache_clear()
    monkeypatch.setenv("STRICT_LOCATOR_ENABLED", "false")
    try:
        compat_lines = "\n".join(_emit_click_text("保存", "button"))
        assert ".first" in compat_lines
    finally:
        get_settings.cache_clear()
