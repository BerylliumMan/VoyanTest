"""068：GitLab 变更影响域。

影响域把「代码路径」与「页面/API 路径」连接起来，变更文件命中影响域后，
再按页面/API 路径从用例步骤中反查受影响用例。
"""

from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, Text

from app.database import Base
from app.tz import now as tz_now


class ImpactArea(Base):
    __tablename__ = "impact_areas"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    # 代码路径 glob：["src/pages/Users.tsx", "src/services/user/"]
    code_patterns = Column(JSON, default=list, nullable=False)
    # 页面/API path：["/users", "/api/users/*", "/reports/:id"]
    surface_patterns = Column(JSON, default=list, nullable=False)
    # broad：命中时执行该影响域关联的全部页面/API 用例
    broad = Column(Boolean, default=False, nullable=False)
    enabled = Column(Boolean, default=True, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=tz_now)
    updated_at = Column(DateTime(timezone=True), default=tz_now, onupdate=tz_now)


class GitLabIntegration(Base):
    __tablename__ = "gitlab_integrations"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    gitlab_project = Column(String(300), nullable=False)
    branch = Column(String(200), nullable=True)
    webhook_secret = Column(String(200), nullable=False)
    environment_id = Column(Integer, ForeignKey("environments.id"), nullable=True)
    enabled = Column(Boolean, default=True, nullable=False)
    last_commit_sha = Column(String(64), nullable=True)
    last_event_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=tz_now)
    updated_at = Column(DateTime(timezone=True), default=tz_now, onupdate=tz_now)
