"""084 Harness 批次接入与失败自愈单测。"""
from __future__ import annotations

import pytest

from core.harness.graph import HarnessNode
from core.harness.runner import HarnessRunner
from core.runner import _orchestrator


@pytest.mark.asyncio
async def test_harness_batch_returns_none_when_disabled(monkeypatch):
    class _S:
        harness_ui_enabled = False
    monkeypatch.setattr("app.config.get_settings", lambda: _S())
    result = await _orchestrator._run_harness_case_in_batch(
        case_id=1,
        rendered_steps=[{"step_order": 1, "structured_step": {"action": "goto", "value": "http://a"}}],
        batch_id=None, run_id=None, environment_id=None, base_url="http://a", db=None,
    )
    assert result is None


@pytest.mark.asyncio
async def test_harness_batch_maps_finished_to_passed(monkeypatch):
    class _S:
        harness_ui_enabled = True
        harness_max_steps = 10
        harness_timeout_s = 30
    monkeypatch.setattr("app.config.get_settings", lambda: _S())

    async def _fake_run(self, *, resume=False):
        for node in self.graph.nodes:
            node.status = "DONE"
        self.context.status = "FINISHED"
        return self.summary()

    monkeypatch.setattr(HarnessRunner, "run", _fake_run)
    saved = {}

    async def _fake_save(case_id, status, start, end, duration, report, log, logs, **kw):
        saved.update({"case_id": case_id, "status": status, "logs": logs, **kw})
        return 123

    monkeypatch.setattr(_orchestrator, "save_run_results", _fake_save)

    result = await _orchestrator._run_harness_case_in_batch(
        case_id=9,
        rendered_steps=[
            {"step_order": 1, "description": "打开", "structured_step": {"action": "goto", "value": "http://a"}},
            {"step_order": 2, "description": "点击", "structured_step": {"action": "click", "selector": "#x"}},
        ],
        batch_id=88, run_id=None, environment_id=None, base_url="http://a", db=None,
    )
    assert result is not None and result["status"] == "passed" and result["run_id"] == 123
    assert saved["case_id"] == 9 and saved["batch_id"] == 88
    assert len(saved["logs"]) == 2 and saved["logs"][0]["level"] == "INFO"


@pytest.mark.asyncio
async def test_harness_heal_uses_library_then_llm_and_writes_back(monkeypatch):
    from core.harness import heal
    from app.services import locator_heal

    class _Loc:
        def __init__(self, sel):
            self.sel = sel

        async def count(self):
            return 1 if "#new" in self.sel else 0

        @property
        def first(self):
            return self

        async def is_visible(self):
            return True

    class _Page:
        async def content(self):
            return "<html><button id='new'>保存</button></html>"

        def locator(self, sel):
            return _Loc(sel)

    node = HarnessNode(order=2, action="click", description="点击保存",
                       params={"element_id": 2, "locator_chain": [{"type": "css", "value": "#missing"}]})
    writes = []

    async def _load(eid):
        return {"ok": True, "chain": [{"type": "css", "value": "#old"}], "name": "保存"}

    async def _suggest(snapshot, *, intent="", old_chain=None):
        return [{"type": "css", "value": "#new"}]

    async def _write(eid, cand, old):
        writes.append((eid, cand))
        return True

    monkeypatch.setattr(locator_heal, "load_element_chain", _load)
    monkeypatch.setattr(locator_heal, "suggest_candidates", _suggest)
    monkeypatch.setattr(locator_heal, "writeback_candidate", _write)

    healed = await heal.heal_node_with_page(_Page(), node)
    assert healed is not None and healed["healed"] is True
    assert writes and writes[0][0] == 2
    assert node.params["locator_chain"][0]["value"] == "#new"

@pytest.mark.asyncio
async def test_harness_batch_releases_db_before_long_run(monkeypatch):
    """089：Harness 长等待前先提交批次会话，避免 idle-in-transaction。"""
    class _S:
        harness_ui_enabled = True
        harness_max_steps = 10
        harness_timeout_s = 30

    monkeypatch.setattr("app.config.get_settings", lambda: _S())

    events = []

    class _DB:
        async def commit(self):
            events.append("commit")

        async def rollback(self):
            events.append("rollback")

    async def _fake_run(self, *, resume=False):
        events.append("run")
        for node in self.graph.nodes:
            node.status = "DONE"
        self.context.status = "FINISHED"
        return self.summary()

    async def _fake_save(*args, **kwargs):
        return 1

    monkeypatch.setattr(HarnessRunner, "run", _fake_run)
    monkeypatch.setattr(_orchestrator, "save_run_results", _fake_save)

    result = await _orchestrator._run_harness_case_in_batch(
        case_id=3,
        rendered_steps=[{"step_order": 1, "structured_step": {"action": "goto", "value": "http://a"}}],
        batch_id=1, run_id=None, environment_id=None, base_url="http://a", db=_DB(),
    )
    assert result is not None and result["status"] == "passed"
    assert events == ["commit", "run"], events
