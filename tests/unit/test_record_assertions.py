"""053 录制即断言：断言事件写入与转换提示词。"""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.routers.recordings import add_recording_assertion as endpoint
from app.routers.recordings.schemas import AssertionCreateRequest
from core import cdp_converter


class FakeRec:
    def __init__(self):
        self.events = []

    def record_event(self, data):
        self.events.append(data)

    @property
    def events_count(self):
        return len(self.events)


def _patch_state(monkeypatch, state):
    import app.routers.recordings as mod
    async def fake_get_session(session_id):
        return state
    async def fake_touch(session_id, events_count=None):
        return
    monkeypatch.setattr(mod, "get_session", fake_get_session)
    monkeypatch.setattr(mod, "touch_session_activity", fake_touch)


def test_add_assertion_records_event(monkeypatch):
    rec = FakeRec()
    state = SimpleNamespace(session_id="s1", user_id=1, status="recording",
                            cdp_session_ref=rec, url="http://x", page_title="X")
    _patch_state(monkeypatch, state)
    resp = asyncio.run(endpoint(
        AssertionCreateRequest(assertion_type="visible", expected="欢迎，admin",
                               selector=".welcome", description="登录后欢迎语"),
        "s1", user=SimpleNamespace(id=1),
    ))
    assert resp.recorded and resp.events_count == 1
    ev = rec.events[0]
    assert ev["event_type"] == "assertion"
    assert ev["tag"] == "visible"
    assert ev["value"] == "欢迎，admin"
    assert ev["selector"] == ".welcome"


def test_add_assertion_validations(monkeypatch):
    state = SimpleNamespace(session_id="s1", user_id=1, status="recording",
                            cdp_session_ref=FakeRec(), url="", page_title="")
    _patch_state(monkeypatch, state)
    with pytest.raises(HTTPException) as e:
        asyncio.run(endpoint(AssertionCreateRequest(expected="  "), "s1", user=SimpleNamespace(id=1)))
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        asyncio.run(endpoint(AssertionCreateRequest(expected="x"), "s1", user=SimpleNamespace(id=2)))
    assert e.value.status_code == 404
    state.status = "stopped"
    with pytest.raises(HTTPException) as e:
        asyncio.run(endpoint(AssertionCreateRequest(expected="x"), "s1", user=SimpleNamespace(id=1)))
    assert e.value.status_code == 409


def test_assertion_timeline_and_prompt():
    line = cdp_converter._format_event_line(
        1, {"event_type": "assertion", "value": "欢迎", "tag": "text", "text": "首页欢迎语"},
    )
    assert "type=assertion" in line and "assertion_type=text" in line
    prompt = cdp_converter.CDP_TO_STEPS_PROMPT
    assert "assert_text" in prompt and "assert_visible" in prompt
    assert "assertion_type" in prompt


def test_rule_converter_keeps_assertions():
    from core.cdp_events_to_steps import events_to_structured_steps
    events = [
        {"event_type": "navigate", "value": "http://x/health", "url": "http://x/health"},
        {"event_type": "assertion", "tag": "text", "value": "status ok", "text": "健康检查"},
        {"event_type": "assertion", "tag": "visible", "value": "ok", "text": "状态徽标", "selector": ".badge"},
    ]
    steps = events_to_structured_steps(events)
    actions = [s["action"] for s in steps]
    assert "assert_text" in actions and "assert_visible" in actions
