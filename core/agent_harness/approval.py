"""092 Agent Harness 审批适配：复用 core.harness.approval 的文件存储，实现跨进程等待。"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


def _key(session_id: str, approval_id: int) -> str:
    return f"agent:{session_id}:{approval_id}"


async def request_agent_approval(
    session_id: str,
    approval_id: int,
    *,
    tool_name: str,
    arguments: dict[str, Any],
    timeout_s: float = 600,
) -> str:
    """阻塞等待审批结果，返回 approved / rejected / timeout。"""
    from core.harness.approval import request_decision

    description = json.dumps(arguments, ensure_ascii=False, default=str)[:1000]
    req = await request_decision(
        _key(session_id, approval_id),
        node_id=str(approval_id),
        order=int(approval_id),
        action=tool_name,
        description=description,
        timeout_s=timeout_s,
    )
    return req.status


def decide_file_approval(session_id: str, approval_id: int, *, approved: bool, comment: str = "") -> None:
    from core.harness.approval import decide

    decide(_key(session_id, approval_id), approved=approved, comment=comment)


def clear_approval(session_id: str, approval_id: int) -> None:
    from core.harness.approval import clear

    try:
        clear(_key(session_id, approval_id))
    except Exception:  # noqa: BLE001
        logger.debug("清理审批文件失败 session=%s approval=%s", session_id, approval_id, exc_info=True)
