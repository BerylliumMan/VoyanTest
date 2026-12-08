# app/models/element.py
# 080 元素库：项目级 UI 元素与定位候选链
from sqlalchemy import (
    Boolean, Column, DateTime, ForeignKey, Integer, String, Text, JSON,
    UniqueConstraint, Index,
)

from app.database import Base
from app.tz import now as tz_now


class UiElement(Base):
    __tablename__ = "ui_elements"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    parent_id = Column(Integer, ForeignKey("ui_elements.id"), nullable=True)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    is_folder = Column(Boolean, nullable=False, default=False)
    locator_type = Column(String(32), nullable=False, default="css")
    locator_value = Column(Text, nullable=True)
    # 有序候选链 [{"type":"role","role":"button","name":"保存","exact":true}, ...]
    locator_chain = Column(JSON, nullable=True)
    shared = Column(Boolean, nullable=False, default=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=tz_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=tz_now, onupdate=tz_now, nullable=False)

    __table_args__ = (
        UniqueConstraint("project_id", "parent_id", "name", name="uq_ui_elements_scope_name"),
        Index("ix_ui_elements_project_parent", "project_id", "parent_id"),
    )
