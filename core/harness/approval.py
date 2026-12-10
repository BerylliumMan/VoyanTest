"""085 Harness 审批：高风险步骤暂停等待人工批准/拒绝。

v1 仅同进程（API 内 harness run）；batch executor 与 API 分属进程时不共享注册表。
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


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
    _event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id, "node_id": self.node_id, "order": self.order,
            "action": self.action, "description": self.description,
            "status": self.status, "created_at": self.created_at,
            "decided_at": self.decided_at, "decided_by": self.decided_by,
            "comment": self.comment,
        }


_requests: dict[str, ApprovalRequest] = {}
_lock = asyncio.Lock()


async def request_decision(run_id: str, *, node_id: str, order: int, action: str,
                           description: str = "", timeout_s: float = 600) -> ApprovalRequest:
    """创建审批请求并等待决定；超时按拒绝处理。"""
    req = ApprovalRequest(run_id=run_id, node_id=node_id, order=order,
                          action=action, description=description)
    async with _lock:
        _requests[run_id] = req
    try:
        await asyncio.wait_for(req._event.wait(), timeout=max(1.0, float(timeout_s)))
    except asyncio.TimeoutError:
        async with _lock:
            if req.status == "pending":
                req.status = "timeout"
                req.comment = req.comment or "审批超时"
                req.decided_at = _now()
        req._event.set()
    logger.info("harness 审批结束 run=%s node=%s status=%s", run_id, node_id, req.status)
    return req


async def decide(run_id: str, *, approved: bool, user_id: int | None = None,
                 comment: str = "") -> Optional[ApprovalRequest]:
    async with _lock:
        req = _requests.get(run_id)
        if req is None or req.status != "pending":
            return req
        req.status = "approved" if approved else "rejected"
        req.decided_by = user_id
        req.comment = comment
        req.decided_at = _now()
        req._event.set()
        return req


def get_request(run_id: str) -> ApprovalRequest | None:
    return _requests.get(run_id)


def pending_requests() -> list[ApprovalRequest]:
    return [r for r in _requests.values() if r.status == "pending"]


def clear(run_id: str) -> None:
    _requests.pop(run_id, None)


def parse_actions(raw: str) -> set[str]:
    return {p.strip().lower() for p in str(raw or "").split(",") if p.strip()}
