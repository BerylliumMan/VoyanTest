"""094：统一项目权限层（app/services/access.py）语义与架构守卫。"""

from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.models.project import Project
from app.services.access import (
    allowed_project_ids,
    can_access_project,
    ensure_project_access,
    ensure_project_access_optional,
    project_scope,
    require_project_admin,
)


class _User:
    def __init__(self, role="tester", project_ids=None, uid=1):
        self.id = uid
        self.role = role
        self.project_ids = project_ids


def test_role_and_project_semantics():
    admin = _User(role="admin")
    dev = _User(project_ids=[47, 48])
    other = _User(project_ids=[45])

    assert allowed_project_ids(admin) is None
    assert allowed_project_ids(dev) == [47, 48]

    ensure_project_access(admin, 1)          # admin 放行任意项目
    ensure_project_access(dev, 47)           # 成员放行
    with pytest.raises(HTTPException) as exc:
        ensure_project_access(dev, 45)
    assert exc.value.status_code == 403

    # None：默认拒绝；显式 optional 才放行
    with pytest.raises(HTTPException) as exc:
        ensure_project_access(dev, None)
    assert exc.value.status_code == 403
    assert ensure_project_access(admin, None) is None
    assert ensure_project_access_optional(dev, None) is None
    ensure_project_access(dev, 47, allow_none=True)

    assert can_access_project(admin, 999) is True
    assert can_access_project(dev, 47) is True
    assert can_access_project(dev, 45) is False
    assert can_access_project(dev, None) is False


def test_project_scope_and_require_admin():
    admin = _User(role="admin")
    dev = _User(project_ids=[47])
    sql = str(
        select(Project.id).where(project_scope(dev, Project.id)).compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "IN (47)" in sql
    # admin: true() 不追加 IN 限制
    sql_admin = str(
        select(Project.id).where(project_scope(admin, Project.id)).compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "IN (" not in sql_admin

    # 非 admin 拒绝（要求管理员）
    with pytest.raises(HTTPException) as exc:
        import asyncio
        asyncio.run(require_project_admin(dev))
    assert exc.value.status_code == 403


def test_architecture_no_duplicate_access_helpers():
    """仓库内只允许 app/services/access.py 定义这些权限 helper；禁止再复制本地实现。"""
    banned = ("ensure_project_access", "_ensure_project_access", "_check_project_access")
    root = Path(__file__).resolve().parents[2] / "app"
    found = []
    for path in root.rglob("*.py"):
        if path.name == "access.py" and path.parent.name == "services":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for name in banned:
            if f"def {name}(" in text:
                found.append(f"{path.relative_to(root.parent)}: def {name}")
    assert found == [], f"发现重复权限 helper：{found}"
