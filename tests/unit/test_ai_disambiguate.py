import json

import pytest

from core import browser_probe


class FakeCaller:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def __call__(self, tool, args):
        self.calls.append((tool, args))
        if not self.responses:
            return {"success": False}
        return self.responses.pop(0)


def _eval_payload(obj):
    return {"success": True, "text": json.dumps(obj)}


@pytest.mark.asyncio
async def test_disambiguate_unique_returns_original():
    caller = FakeCaller([_eval_payload({"ok": True, "count": 1, "candidates": []})])
    r = await browser_probe.disambiguate_selector(caller, "#save")
    assert r["ok"] and r["selector"] == "#save" and r["method"] == "unique"


@pytest.mark.asyncio
async def test_disambiguate_no_match():
    caller = FakeCaller([_eval_payload({"ok": True, "count": 0, "candidates": []})])
    r = await browser_probe.disambiguate_selector(caller, "#none")
    assert not r["ok"] and r["error"] == "no_match"


@pytest.mark.asyncio
async def test_disambiguate_llm_picks_and_marks(monkeypatch):
    cands = [
        {"index": 0, "text": "删除", "visible": True, "disabled": False},
        {"index": 1, "text": "删除", "visible": True, "disabled": False},
    ]
    caller = FakeCaller([
        _eval_payload({"ok": True, "count": 2, "candidates": cands}),
        _eval_payload({"ok": True}),
    ])

    async def fake_llm(candidates, intent):
        assert "删除" in intent
        return 1

    monkeypatch.setattr(browser_probe, "_pick_with_llm", fake_llm)
    r = await browser_probe.disambiguate_selector(caller, ".dup", "点击【删除】")
    assert r["ok"] and r["index"] == 1 and r["method"] == "llm"
    assert r["selector"] == '[data-vt-pick="1"]'


@pytest.mark.asyncio
async def test_disambiguate_heuristic_when_llm_unavailable(monkeypatch):
    cands = [
        {"index": 0, "text": "保存", "visible": False, "disabled": False},
        {"index": 1, "text": "保存", "visible": True, "disabled": False},
    ]
    caller = FakeCaller([
        _eval_payload({"ok": True, "count": 2, "candidates": cands}),
        _eval_payload({"ok": True}),
    ])

    async def none_llm(candidates, intent):
        return None

    monkeypatch.setattr(browser_probe, "_pick_with_llm", none_llm)
    r = await browser_probe.disambiguate_selector(caller, ".btn", "点击【保存】")
    assert r["ok"] and r["index"] == 1 and r["method"] == "heuristic"
