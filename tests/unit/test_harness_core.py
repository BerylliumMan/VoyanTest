"""083 Harness 内核单测：图编译、检查点、trace、工具层。"""
from __future__ import annotations

import json

import pytest

from core.harness.context import RunContext, new_run_id
from core.harness.graph import HarnessNode, compile_case_steps, load_checkpoint, save_checkpoint
from core.harness.tools import ToolInvoker
from core.harness.trace import TraceRecorder


def test_compile_steps_maps_actions_and_params():
    steps = [
        {"order": 1, "description": "打开", "structured_step": {"action": "goto", "value": "http://a"}},
        {"order": 2, "description": "点击", "structured_step": {"action": "browser_click", "selector": "#save", "target_name": "保存"}},
        {"order": 3, "description": "输入", "structured_step": {"action": "fill", "value": "tester", "locator_chain": [{"type": "role", "role": "textbox", "name": "用户名"}]}},
    ]
    graph = compile_case_steps(steps)
    assert [n.action for n in graph.nodes] == ["goto", "click", "fill"]
    assert graph.nodes[1].params["selector"] == "#save"
    assert graph.nodes[2].params["value"] == "tester"
    assert graph.nodes[2].params["locator_chain"][0]["role"] == "textbox"


def test_checkpoint_roundtrip(tmp_path):
    ctx = RunContext(run_id="r1", case_id=1, case_name="c", project_id=1, user_id=1,
                     artifacts_dir=str(tmp_path), steps_total=1)
    graph = compile_case_steps([{"order": 1, "structured_step": {"action": "goto", "value": "http://a"}}])
    graph.nodes[0].status = "DONE"
    save_checkpoint(tmp_path, ctx, graph)
    loaded = load_checkpoint(tmp_path)
    assert loaded is not None
    c2, g2 = loaded
    assert c2.run_id == "r1" and g2.cursor == 1 and g2.nodes[0].action == "goto"


def test_trace_jsonl_roundtrip(tmp_path):
    trace = TraceRecorder("r1", tmp_path / "trace.jsonl")
    trace.record("step_start", order=1, action="click")
    trace.record("step_end", order=1, ok=True)
    rows = TraceRecorder("r1", tmp_path / "trace.jsonl").read_all()
    assert len(rows) == 2 and rows[0]["type"] == "step_start" and rows[1]["ok"] is True


class _FakeLocator:
    def __init__(self, count=1, visible=True):
        self._count = count
        self._visible = visible
        self.clicked = 0
        self.filled = None

    @property
    def first(self):
        return self

    async def count(self):
        return self._count

    async def is_visible(self):
        return self._visible

    async def click(self, **kwargs):
        self.clicked += 1

    async def dblclick(self, **kwargs):
        self.clicked += 1

    async def fill(self, value, **kwargs):
        self.filled = value

    async def select_option(self, value, **kwargs):
        self.filled = value

    async def hover(self, **kwargs):
        pass

    async def to_contain_text(self, *args, **kwargs):
        pass


class _FakeCollection:
    def __init__(self, loc):
        self._loc = loc

    @property
    def first(self):
        return self._loc

    async def count(self):
        return await self._loc.count()

    async def is_visible(self):
        return await self._loc.is_visible()


class _FakePage:
    def __init__(self, loc=None):
        self.loc = loc or _FakeLocator()

    def locator(self, selector):
        return _FakeCollection(self.loc)

    def get_by_text(self, text, exact=False):
        return _FakeCollection(self.loc)

    async def screenshot(self, path=None, full_page=False):
        with open(path, "wb") as fh:
            fh.write(b"png")

    async def goto(self, url, **kwargs):
        self.url = url


def _ctx(tmp_path):
    return RunContext(run_id="r1", case_id=1, case_name="c", project_id=1, user_id=1,
                      artifacts_dir=str(tmp_path))


@pytest.mark.asyncio
async def test_tool_click_requires_unique_selector(tmp_path):
    page = _FakePage(_FakeLocator(count=1))
    invoker = ToolInvoker(page, _ctx(tmp_path), TraceRecorder("r1", tmp_path / "t.jsonl"))
    node = HarnessNode(order=1, action="click", params={"selector": "#save"})
    result = await invoker.invoke("click", node)
    assert result.ok and page.loc.clicked == 1

    page.loc = _FakeLocator(count=2)
    bad = await invoker.invoke("click", node)
    assert not bad.ok and "唯一" in (bad.error or "")


@pytest.mark.asyncio
async def test_tool_fill_and_screenshot(tmp_path):
    page = _FakePage(_FakeLocator(visible=True))
    invoker = ToolInvoker(page, _ctx(tmp_path), TraceRecorder("r1", tmp_path / "t.jsonl"))
    node = HarnessNode(order=2, action="fill",
                       params={"selector": "input", "value": "tester"})
    result = await invoker.invoke("fill", node)
    assert result.ok and page.loc.filled == "tester"
    shot = await invoker.screenshot(node)
    assert shot.endswith("step_2.png")


def test_run_context_serialization():
    ctx = RunContext(run_id=new_run_id(), case_id=1, case_name="c", project_id=1, user_id=1, steps_total=2)
    data = json.loads(json.dumps(ctx.to_dict()))
    assert RunContext.from_dict(data).run_id == ctx.run_id
