"""085/087 Harness 审批：高风险步骤暂停等待人工批准/拒绝。

v2（087）：审批单落盘到共享目录，API 与 worker 进程可跨进程共享；
同进程内仍保留内存镜像以即时唤醒等待者。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

POLL_INTERVAL_S = 0.5


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def approval_dir() -> Path:
    raw = os.environ.get("HARNESS_APPROVAL_DIR") or "data/harness/approvals"
    path = Path(raw)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _path(run_id: str) -> Path:
    safe = "".join(ch for ch in run_id if ch.isalnum() or ch in "-_")
    return approval_dir() / f"{safe}.json"


def _read(run_id: str) -> Optional["ApprovalRequest"]:
    p = _path(run_id)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return ApprovalRequest(**{k: v for k, v in data.items() if k in _FIELDS})
    except (OSError, json.JSONDecodeError, TypeError):
        return None


def _write(req: "ApprovalRequest") -> None:
    p = _path(req.run_id)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(req.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


@dataclass
class ApprovalRequest:
    run_id: str
    node_id: str
    order: int
    action: str
    description: str = ""
    status: str = "pending"          # pending / approved / rejected / timeout
    created_at: str = field(default_factory=_now)
    decided_at: str | None = None
    decided_by: int | None = None
    comment: str = ""
    case_id: int | None = None
    case_name: str = ""
    project_id: int | None = None
    _event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id, "node_id": self.node_id, "order": self.order,
            "action": self.action, "description": self.description,
            "status": self.status, "created_at": self.created_at,
            "decided_at": self.decided_at, "decided_by": self.decided_by,
            "comment": self.comment, "case_id": self.case_id,
            "case_name": self.case_name, "project_id": self.project_id,
        }


_FIELDS = set(ApprovalRequest.__dataclass_fields__) - {"_event"}
_requests: dict[str, ApprovalRequest] = {}


def _merge_remote(local: ApprovalRequest) -> ApprovalRequest:
    """读取磁盘上的最新决定并合并到本地对象。"""
    remote = _read(local.run_id)
    if remote is None:
        return local
    for name in ("status", "decided_at", "decided_by", "comment"):
        setattr(local, name, getattr(remote, name))
    local.case_id = remote.case_id or local.case_id
    local.case_name = remote.case_name or local.case_name
    local.project_id = remote.project_id or local.project_id
    return local


async def request_decision(run_id: str, *, node_id: str, order: int, action: str,
                           description: str = "", timeout_s: float = 600,
                           case_id: int | None = None, case_name: str = "",
                           project_id: int | None = None,
                           stop_check: Callable[[], bool] | None = None) -> ApprovalRequest:
    """创建审批请求并等待决定；决定可来自本进程或其他进程（API）。"""
    req = ApprovalRequest(run_id=run_id, node_id=node_id, order=order,
                          action=action, description=description,
                          case_id=case_id, case_name=case_name, project_id=project_id)
    _requests[run_id] = req
    _write(req)
    deadline = asyncio.get_running_loop().time() + max(1.0, float(timeout_s))
    try:
        while req.status == "pending":
            if stop_check is not None and stop_check():
                req.status = "stopped"
                _write(req)
                break
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            try:
                await asyncio.wait_for(req._event.wait(), timeout=min(POLL_INTERVAL_S, remaining))
            except asyncio.TimeoutError:
                pass
            if req.status == "pending":
                _merge_remote(req)
        if req.status == "pending":
            req.status = "timeout"
            req.comment = req.comment or "审批超时"
            req.decided_at = _now()
            _write(req)
    finally:
        logger.info("harness 审批结束 run=%s node=%s status=%s", run_id, node_id, req.status)
    return req


def decide(run_id: str, *, approved: bool, user_id: int | None = None,
           comment: str = "") -> Optional[ApprovalRequest]:
    remote = _read(run_id)
    local = _requests.get(run_id)
    if remote is None and local is None:
        return None
    req = remote or local  # type: ignore[assignment]
    if req.status != "pending":
        if local is not None and local is not req:
            _merge_remote(local)
            return local
        return req
    req.status = "approved" if approved else "rejected"
    req.decided_by = user_id
    req.comment = comment
    req.decided_at = _now()
    _write(req)
    if local is not None:
        _merge_remote(local)
        local._event.set()
    return req


def get_request(run_id: str) -> ApprovalRequest | None:
    local = _requests.get(run_id)
    if local is not None:
        return _merge_remote(local)
    return _read(run_id)


def pending_requests() -> list[ApprovalRequest]:
    seen: dict[str, ApprovalRequest] = {}
    try:
        for p in approval_dir().glob("*.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                req = ApprovalRequest(**{k: v for k, v in data.items() if k in _FIELDS})
            except (OSError, json.JSONDecodeError, TypeError):
                continue
            if req.status == "pending":
                seen[req.run_id] = req
    except OSError:
        pass
    for run_id, req in _requests.items():
        if req.status == "pending" and run_id not in seen:
            seen[run_id] = req
    return list(seen.values())


def clear(run_id: str) -> None:
    _requests.pop(run_id, None)
    try:
        _path(run_id).unlink(missing_ok=True)
    except OSError:
        pass


def parse_actions(raw: str) -> set[str]:
    return {p.strip().lower() for p in str(raw or "").split(",") if p.strip()}
