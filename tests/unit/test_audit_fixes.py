"""代码审计回归：harness 会话/审批越权、started_at 覆盖、审批期间 stop、steering 重复注入。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.models.agent_harness import AgentApproval, AgentSession, HarnessMessage
from app.models.auth import User
from app.models.project import Project
from app.services import agent_harness as svc
from core.agent_harness.loop import AgentLoop, LoopResult
from core.agent_harness.runner import SessionRuntime


@pytest_asyncio.fixture
async def env():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.db_models  # noqa: F401
    from app.database import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        project = Project(name="审计项目")
        db.add(project)
        await db.flush()
        member = User(username="member", password_hash="x", role="tester", status="active", project_ids=[project.id])
        outsider = User(username="outsider", password_hash="x", role="tester", status="active", project_ids=[])
        admin = User(username="admin", password_hash="x", role="admin", status="active")
        db.add_all([member, outsider, admin])
        await db.flush()

        own = AgentSession(id="s-own", project_id=None, created_by=member.id, title="无项目会话", goal="g", status="queued")
        proj = AgentSession(id="s-proj", project_id=project.id, created_by=member.id, title="项目会话", goal="g", status="queued")
        db.add_all([own, proj])
        await db.flush()
        db.add_all([
            AgentApproval(session_id="s-proj", tool_name="browser_click", arguments={"secret": "x"}, status="pending"),
            AgentApproval(session_id="s-own", tool_name="browser_click", arguments={}, status="pending"),
        ])
        await db.commit()
        yield SimpleNamespace(db=db, maker=maker, project=project, member=member, outsider=outsider, admin=admin)


@pytest.mark.asyncio
async def test_projectless_session_access(env):
    db, member, outsider, admin = env.db, env.member, env.outsider, env.admin
    # 创建者可读自己的无项目会话；其他非 admin 不可读
    row = await svc.get_session_row(db, "s-own", member)
    assert row.id == "s-own"
    with pytest.raises(HTTPException) as exc:
        await svc.get_session_row(db, "s-own", outsider)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException):
        await svc.get_session_row(db, "s-proj", outsider)
    assert (await svc.get_session_row(db, "s-own", admin)).id == "s-own"

    # 列表：成员能看到自己的无项目会话；outsider 看不到
    member_ids = {s["id"] for s in await svc.list_sessions(db, member)}
    assert {"s-own", "s-proj"} <= member_ids
    assert await svc.list_sessions(db, outsider) == []


@pytest.mark.asyncio
async def test_approval_list_scoped_by_access(env):
    db, member, outsider, admin = env.db, env.member, env.outsider, env.admin
    # 成员只看到自己有权限会话的审批（含无项目 own 会话）
    mine = await svc.list_approvals(db, user=member)
    assert {a["session_id"] for a in mine} == {"s-proj", "s-own"}
    # outsider 无任何可见审批；admin 全量
    assert await svc.list_approvals(db, user=outsider) == []
    assert len(await svc.list_approvals(db, user=admin)) == 2
    # 指定 session_id 也受同样的范围过滤
    assert await svc.list_approvals(db, "s-proj", user=outsider) == []


@pytest.mark.asyncio
async def test_update_status_preserves_started_at(env):
    from datetime import datetime, timedelta, timezone

    db = env.db
    old = datetime(2026, 1, 1, tzinfo=timezone.utc)
    row = await db.get(AgentSession, "s-proj")
    row.started_at = old
    await db.commit()
    await svc.update_status(db, "s-proj", "running")
    db.expire_all()
    row = await db.get(AgentSession, "s-proj")
    assert row.started_at.replace(tzinfo=timezone.utc) == old
    assert row.finished_at is None


@pytest.mark.asyncio
async def test_take_steering_skips_consumed(env, monkeypatch):
    import app.database as database

    monkeypatch.setattr(database, "AsyncSessionLocal", env.maker)
    db = env.db
    db.add_all([
        HarnessMessage(session_id="s-proj", role="user", content="旧消息", consumed_seq=1),
        HarnessMessage(session_id="s-proj", role="user", content="新消息", consumed_seq=0),
    ])
    await db.commit()
    runtime = SessionRuntime("s-proj")
    assert await runtime.take_steering() == ["新消息"]
    assert await runtime.take_steering() == []


class _Runtime:
    def __init__(self):
        self.status = "queued"
        self.events = []
        self.approvals = []
        self.steering = []

    async def emit(self, type_, payload=None, summary=None):
        self.events.append({"type": type_, "payload": payload or {}, "summary": summary})
        return len(self.events)

    async def get_status(self):
        return self.status

    async def set_status(self, status):
        self.status = status

    async def take_steering(self):
        return []

    async def create_approval(self, tool_name, arguments, event_seq):
        self.approvals.append({"tool_name": tool_name, "event_seq": event_seq})
        return {"id": 1}

    async def wait_approval(self, approval_id, timeout_s):
        # 模拟等待审批期间用户 stop：路由把状态置为 stopping
        self.status = "stopping"
        return "rejected"

    async def heartbeat(self):
        return None


class _Gateway:
    def __init__(self, responses):
        self.responses = list(responses)

    async def chat(self, messages, tools=None, **kwargs):
        return self.responses.pop(0)


class _ToolBus:
    def __init__(self):
        self.calls = []

    async def execute(self, name, args):
        self.calls.append((name, args))
        return {"ok": True, "summary": "ok"}


class _Profile:
    tool_allowlist = ["browser_click", "finish"]
    approval_tools = ["browser_click"]
    system_prompt = "test"


@pytest.mark.asyncio
async def test_loop_stop_during_approval_returns_cancelled():
    from core.agent_harness.context import ContextBuilder
    from core.agent_harness.loop import AgentLoop
    from core.agent_harness.policy import evaluate_policy

    runtime = _Runtime()
    toolbus = _ToolBus()
    gateway = _Gateway([
        {"content": "点击", "tool_calls": [{"id": "1", "name": "browser_click", "arguments": {"target": "e1"}}], "usage": {}},
        {"content": "不该再执行", "tool_calls": [{"id": "2", "name": "finish", "arguments": {"status": "completed"}}], "usage": {}},
    ])
    loop = AgentLoop(
        runtime=runtime,
        gateway=gateway,
        toolbus=toolbus,
        context=ContextBuilder(profile=_Profile(), goal="g", tools=[]),
        tools=[],
        policy=lambda _loop, name: evaluate_policy(_Profile(), name),
        max_turns=5,
        max_tool_calls=10,
        timeout_s=60,
    )
    result = await loop.run()
    assert result.status == "cancelled"
    assert toolbus.calls == []
    # 审批记录的是 tool_call 事件的真实序号
    tool_call_no = next(i for i, e in enumerate(runtime.events, start=1) if e["type"] == "tool_call")
    assert runtime.approvals[0]["event_seq"] == tool_call_no
    # stop 后状态不被覆盖回 running
    assert runtime.status == "stopping"
    assert any(e["type"] == "approval_result" for e in runtime.events)
