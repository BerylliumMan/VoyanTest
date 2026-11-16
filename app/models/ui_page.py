"""064：前端仓库、UI 页面、页面-用例关联与生成预览。"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from app.database import Base
from app.tz import now as tz_now


class FrontendRepoBinding(Base):
    __tablename__ = "frontend_repo_bindings"
    __table_args__ = (UniqueConstraint("project_id", name="uq_frontend_repo_binding_project"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    repo_url = Column(String(500), nullable=False)
    branch = Column(String(200), nullable=False, default="main")
    auth_type = Column(String(16), nullable=False, default="https_token")
    auth_secret = Column(Text, nullable=True)
    source_root = Column(String(300), nullable=True)
    sync_mode = Column(String(16), nullable=False, default="manual")
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    last_commit = Column(String(64), nullable=True)
    last_error = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=tz_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=tz_now, onupdate=tz_now, nullable=False)


class UiPage(Base):
    __tablename__ = "ui_pages"
    __table_args__ = (
        UniqueConstraint("project_id", "route", name="uq_ui_pages_project_route"),
        Index("ix_ui_pages_project_status", "project_id", "status"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    route = Column(String(500), nullable=False)
    name = Column(String(200), nullable=False, default="")
    component_path = Column(String(500), nullable=True)
    page_title = Column(String(300), nullable=True)
    # active | dynamic | offline | failed
    status = Column(String(16), nullable=False, default="active")
    elements = Column(JSON, nullable=True)
    screenshot_path = Column(String(500), nullable=True)
    last_seen_commit = Column(String(64), nullable=True)
    last_crawled_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=tz_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=tz_now, onupdate=tz_now, nullable=False)


class UiPageCaseLink(Base):
    __tablename__ = "ui_page_case_links"
    __table_args__ = (
        UniqueConstraint("page_id", "case_id", name="uq_ui_page_case_link"),
        Index("ix_ui_page_case_links_case", "case_id"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    page_id = Column(Integer, ForeignKey("ui_pages.id", ondelete="CASCADE"), nullable=False, index=True)
    case_id = Column(Integer, ForeignKey("test_cases.id", ondelete="CASCADE"), nullable=False)
    source = Column(String(16), nullable=False, default="generated")
    created_at = Column(DateTime(timezone=True), default=tz_now, nullable=False)


class UiGenerationSession(Base):
    __tablename__ = "ui_generation_sessions"

    id = Column(String(64), primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    environment_id = Column(Integer, nullable=True)
    page_ids = Column(JSON, nullable=True)
    status = Column(String(16), nullable=False, default="completed")
    cases = Column(JSON, nullable=True)
    warnings = Column(JSON, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=tz_now, nullable=False)
