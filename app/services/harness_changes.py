"""098 Harness 写入变更记录与审计。

写工具在审批通过并落库后调用 `record_change`：
- 写 `harness_changes`（Before/After 快照、来源会话、摘要）
- 同步写 `audit_logs`：`harness.<entity_type>_<action>`，details 带 session/entity/summary
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from sqlalchemy import select

from app.db_models import HarnessChange

logger = logging.getLogger(__name__)


def _jsonable(value: Any, depth: int = 0) -> Any:
    """把快照转成可 JSON 序列化结构；仅用于 before/after 摘要。"""
    if depth > 8:
        return "..."
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _jsonable(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v, depth + 1) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_jsonable(v, depth + 1) for v in value), key=str)
    return str(value)


async def record_change(
    db,
    *,
    project_id: int | None,
    entity_type: str,
    entity_id: Any,
    action: str,
    session_id: str | None = None,
    summary: str = "",
    before: Any = None,
    after: Any = None,
    user_id: int | None = None,
) -> HarnessChange:
    """记录一次已生效的 Harness 写入；`user_id=None` 时跳过审计但仍落变更。"""
    before_json = _jsonable(before) if before is not None else None
    after_json = _jsonable(after) if after is not None else None
    row = HarnessChange(
        project_id=project_id,
        entity_type=str(entity_type or "")[:32],
        entity_id=str(entity_id if entity_id is not None else "")[:64],
        action=str(action or "update")[:32],
        session_id=str(session_id)[:32] if session_id else None,
        summary=str(summary or "")[:2000],
        before=before_json,
        after=after_json,
    )
    db.add(row)
    await db.flush()
    if user_id is not None:
        from app.auth import log_audit

        entity = str(entity_type or "entity")
        await log_audit(
            db,
            user_id,
            f"harness.{row.action}"[:100],
            details={
                "session_id": session_id,
                "entity_type": entity,
                "entity_id": row.entity_id,
                "summary": row.summary,
                "project_id": project_id,
                "change_id": row.id,
            },
        )
    else:
        await db.commit()
    try:
        await db.refresh(row)
    except Exception:  # noqa: BLE001
        logger.debug("record_change refresh failed id=%s", row.id, exc_info=True)
    return row


def _change_dict(row: HarnessChange) -> dict:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "action": row.action,
        "session_id": row.session_id,
        "summary": row.summary or "",
        "before": row.before,
        "after": row.after,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def list_changes(
    db,
    *,
    project_id: int | None = None,
    project_ids: list[int] | None = None,
    entity_type: str | None = None,
    entity_id: str | int | None = None,
    limit: int = 50,
) -> list[dict]:
    stmt = select(HarnessChange)
    if project_id is not None:
        stmt = stmt.where(HarnessChange.project_id == project_id)
    if project_ids is not None:
        stmt = stmt.where(HarnessChange.project_id.in_([int(x) for x in project_ids]))
    if entity_type:
        stmt = stmt.where(HarnessChange.entity_type == str(entity_type))
    if entity_id is not None and str(entity_id) != "":
        stmt = stmt.where(HarnessChange.entity_id == str(entity_id))
    stmt = stmt.order_by(HarnessChange.created_at.desc(), HarnessChange.id.desc())
    try:
        limit_n = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        limit_n = 50
    rows = (await db.execute(stmt.limit(limit_n))).scalars().all()
    return [_change_dict(r) for r in rows]
