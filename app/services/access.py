"""统一项目权限层（094）。

历史上有 19 份重复的 `ensure_project_access` 实现（api_test 路由、quality、chat、
visual、agent_harness、test_plan），语义还不一致；新代码一律从这里导入。
本模块依赖 `app.auth.get_user_project_filter`（保持单一数据源），不反向依赖路由。
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import true

from app.auth import get_user_project_filter

DENIED_DETAIL = "无权访问该项目"


def allowed_project_ids(user: Any) -> list[int] | None:
    """admin 返回 None（不限项目）；其他用户返回 project_ids 列表。"""
    return get_user_project_filter(user)


def ensure_project_access(user: Any, project_id: int | None, *, allow_none: bool = False) -> None:
    """admin 放行；非项目成员 403。

    `project_id is None` 默认拒绝（避免把“未知项目”误当放行），需要“未绑定项目”
    语义的场景显式使用 `ensure_project_access_optional` / `allow_none=True`。
    """
    if getattr(user, "role", None) == "admin":
        return
    if project_id is None:
        if allow_none:
            return
        raise HTTPException(status_code=403, detail=DENIED_DETAIL)
    allowed = allowed_project_ids(user)
    if allowed is not None and int(project_id) not in [int(x) for x in allowed]:
        raise HTTPException(status_code=403, detail=DENIED_DETAIL)


def ensure_project_access_optional(user: Any, project_id: int | None) -> None:
    """project_id 为 None 时放行；否则同 ensure_project_access（聊天/旧 Harness 兼容）。"""
    ensure_project_access(user, project_id, allow_none=True)


def can_access_project(user: Any, project_id: int | None) -> bool:
    """无异常版本：admin/项目成员为 True；None 视为不可访问。"""
    if getattr(user, "role", None) == "admin":
        return True
    if project_id is None:
        return False
    allowed = allowed_project_ids(user)
    return allowed is None or int(project_id) in [int(x) for x in allowed]


def project_scope(user: Any, column):
    """SQLAlchemy 过滤条件：admin 不限（true()），否则 column IN project_ids。"""
    allowed = allowed_project_ids(user)
    if allowed is None:
        return true()
    return column.in_(allowed)


async def require_project_admin(user: Any) -> None:
    """需要管理员权限；非 admin 抛 403。"""
    if getattr(user, "role", None) != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
