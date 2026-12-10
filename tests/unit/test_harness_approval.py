"""085 Harness 审批单测。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from core.harness import approval
from core.harness.graph import HarnessNode
from core.harness.runner import HarnessRunner


def test_parse_actions():
    assert approval.parse_actions(" upload, DELETE ,,submit ") == {"upload", "delete", "submit"}


@pytest.mark.asyncio
async def test_request_and_approve():
    async def _run():
        return await approval.request_decision("r1", node_id="step-2", order=2,
                                               action="click", timeout_s=2)

    task = asyncio.create_task(_run())
    await asyncio.sleep(0.05)
    assert approval.get_request("r1").status == "pending"
    assert len(approval.pending_requests()) == 1
    req = await approval.decide("r1", approved=True, user_id=7, comment="ok")
    assert req.status == "approved"
    done = await task
    assert done.status == "approved" and done.decided_by == 7
    approval.clear("r1")
    assert approval.pending_requests() == []


@pytest.mark.asyncio
async def test_reject_and_timeout():
    async def _run(run_id):
        return await approval.request_decision(run_id, node_id="step-2", order=2,
                                               action="click", timeout_s=2)

    task = asyncio.create_task(_run("r2"))
    await asyncio.sleep(0.02)
    await approval.decide("r2", approved=False, comment="不行")
    assert (await task).status == "rejected"
    approval.clear("r2")

    timed = await approval.request_decision("r3", node_id="step-1", order=1,
                                            action="click", timeout_s=0.1)
    assert timed.status == "timeout" and "超时" in timed.comment
    approval.clear("r3")


def test_runner_requires_approval(monkeypatch):
    monkeypatch.setattr("app.config.get_settings", lambda: SimpleNamespace(
        harness_approval_enabled=True, harness_approval_actions="upload,delete",
    ))
    runner = HarnessRunner.__new__(HarnessRunner)
    assert runner._requires_approval(HarnessNode(order=1, action="delete")) is True
    assert runner._requires_approval(HarnessNode(order=1, action="click")) is False
    node = HarnessNode(order=2, action="click")
    node.params["requires_approval"] = True
    assert runner._requires_approval(node) is True

    monkeypatch.setattr("app.config.get_settings", lambda: SimpleNamespace(
        harness_approval_enabled=False, harness_approval_actions="delete",
    ))
    assert runner._requires_approval(HarnessNode(order=1, action="delete")) is False
