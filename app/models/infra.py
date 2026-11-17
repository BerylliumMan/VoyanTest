"""062：多进程运行时的 worker 心跳。"""

from sqlalchemy import Column, DateTime, Integer, JSON, String, Text
from sqlalchemy.sql import func

from app.database import Base


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"

    id = Column(Integer, primary_key=True, index=True)
    worker_id = Column(String(128), nullable=False, unique=True, index=True)
    hostname = Column(String(128), nullable=False)
    pid = Column(Integer, nullable=False)
    status = Column(String(16), nullable=False, default="live")
    started_at = Column(DateTime(timezone=True), default=func.now())
    heartbeat_at = Column(DateTime(timezone=True), default=func.now(), index=True)


class BatchControl(Base):
    """062：跨 worker 的批次停止标记（内存 set 只在单进程可见）。"""
    __tablename__ = "batch_controls"

    id = Column(Integer, primary_key=True, index=True)
    batch_id = Column(Integer, nullable=False, unique=True, index=True)
    stop_requested = Column(Integer, nullable=False, default=0)
    pause_requested = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime(timezone=True), default=func.now(), onupdate=func.now())


class QueuedJob(Base):
    """062：PostgreSQL 任务队列（默认关闭，queue_enabled=true 启用）。"""
    __tablename__ = "queued_jobs"

    id = Column(Integer, primary_key=True, index=True)
    kind = Column(String(32), nullable=False, index=True)
    payload = Column(JSON, nullable=False, default=dict)
    status = Column(String(16), nullable=False, default="queued", index=True)
    priority = Column(Integer, nullable=False, default=0)
    owner_worker_id = Column(String(128), nullable=True, index=True)
    attempts = Column(Integer, nullable=False, default=0)
    error = Column(Text, nullable=True)
    result = Column(JSON, nullable=True)
    created_by = Column(Integer, nullable=True, index=True)
    scheduled_at = Column(DateTime(timezone=True), default=func.now())
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=func.now())
