"""075：项目级浏览器登录态池（Cookies + localStorage）。"""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String

from app.database import Base
from app.tz import now as tz_now


class StorageState(Base):
    __tablename__ = "storage_states"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    data = Column(JSON, nullable=False, default=dict)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=tz_now)
