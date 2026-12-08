"""080：定位链回放解析与脚本生成。"""
from __future__ import annotations

from core.replay_resolve import build_replay_from_step
from core.script_templates import try_build_templated_script


def _step():
    return {
        "step_order": 2,
        "description": "点击保存",
        "structured_step": {
            "action": "click",
            "target_name": "保存",
            "locator_chain": [
                {"type": "role", "role": "button", "name": "保存"},
                {"type": "css", "value": "#save"},
            ],
        },
    }


def test_replay_codegen_chain():
    rp = build_replay_from_step(_step(), action="", selector=None, value=None)
    assert rp["strategy"] == "codegen_chain"
    assert rp["locator_chain"][0].startswith("page.get_by_role")


def test_templated_script_contains_chain_probe():
    script = try_build_templated_script(case_id=1, steps=[_step()], base_url="http://example/")
    assert script
    assert "_vt_chain" in script
    assert "for _vt_spec in _vt_chain" in script
    assert "count() == 1" in script
