"""085 Harness 审批单测。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from core.harness import approval
from core.harness.graph import HarnessNode
from core.harness.runner import HarnessRunner


def test_parse_actions(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_APPROVAL_DIR", str(tmp_path))
    assert approval.parse_actions(" upload, DELETE ,,submit ") == {"upload", "delete", "submit"}


@pytest.mark.asyncio
async def test_request_and_approve(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_APPROVAL_DIR", str(tmp_path))
    async def _run():
        return await approval.request_decision("r1", node_id="step-2", order=2,
                                               action="click", timeout_s=2)

    task = asyncio.create_task(_run())
    await asyncio.sleep(0.05)
    assert approval.get_request("r1").status == "pending"
    assert len(approval.pending_requests()) == 1
    req = approval.decide("r1", approved=True, user_id=7, comment="ok")
    assert req.status == "approved"
    done = await task
    assert done.status == "approved" and done.decided_by == 7
    approval.clear("r1")
    assert approval.pending_requests() == []


@pytest.mark.asyncio
async def test_reject_and_timeout(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_APPROVAL_DIR", str(tmp_path))
    async def _run(run_id):
        return await approval.request_decision(run_id, node_id="step-2", order=2,
                                               action="click", timeout_s=2)

    task = asyncio.create_task(_run("r2"))
    await asyncio.sleep(0.02)
    approval.decide("r2", approved=False, comment="不行")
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


@pytest.mark.asyncio
async def test_cross_process_decision(tmp_path, monkeypatch):
    """087：其他进程直接改审批文件，等待中的 runner 能感知。"""
    from core.harness.approval import _path

    monkeypatch.setenv("HARNESS_APPROVAL_DIR", str(tmp_path))
    task = asyncio.create_task(approval.request_decision(
        "r9", node_id="step-2", order=2, action="click", timeout_s=5))
    for _ in range(40):
        if _path("r9").exists():
            break
        await asyncio.sleep(0.05)
    data = json.loads(_path("r9").read_text(encoding="utf-8"))
    data.update({"status": "approved", "decided_by": 9, "comment": "外部批准",
                 "decided_at": "2026-12-11T00:00:00+08:00"})
    _path("r9").write_text(json.dumps(data), encoding="utf-8")
    done = await task
    assert done.status == "approved" and done.decided_by == 9
