"""092 Agent Harness 数据模型。

六张表：
- harness_profiles    Agent Profile（系统提示、工具白名单、审批策略、预算）
- harness_sessions    一次 Agent 会话（目标、状态、owner、预算使用）
- harness_messages    用户/助手消息（运行中 steer 也写这里）
- harness_events      append-only 事件流（thought/tool_call/tool_result/approval/checkpoint/...）
- harness_approvals   工具审批
- harness_artifacts   会话产物（截图/报告/文件）
"""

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


class AgentProfile(Base):
    __tablename__ = "harness_profiles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(64), nullable=False, unique=True)
    display_name = Column(String(128), nullable=False, default="")
    description = Column(Text, nullable=True)
    system_prompt = Column(Text, nullable=False, default="")
    tool_allowlist = Column(JSON, nullable=False, default=list)
    approval_tools = Column(JSON, nullable=False, default=list)
    max_turns = Column(Integer, nullable=False, default=20)
    max_tool_calls = Column(Integer, nullable=False, default=60)
    timeout_s = Column(Integer, nullable=False, default=900)
    is_builtin = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=tz_now, onupdate=tz_now)


class AgentSession(Base):
    __tablename__ = "harness_sessions"

    id = Column(String(32), primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)
    profile_id = Column(Integer, ForeignKey("harness_profiles.id", ondelete="SET NULL"), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    title = Column(String(200), nullable=False, default="")
    goal = Column(Text, nullable=False, default="")
    status = Column(String(24), nullable=False, default="queued")
    owner_worker_id = Column(String(128), nullable=True)
    model = Column(String(128), nullable=True)
    turns_used = Column(Integer, nullable=False, default=0)
    tool_calls_used = Column(Integer, nullable=False, default=0)
    last_error = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    heartbeat_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=tz_now, onupdate=tz_now)

    __table_args__ = (
        Index("ix_harness_sessions_project_status", "project_id", "status"),
        Index("ix_harness_sessions_owner_heartbeat", "owner_worker_id", "heartbeat_at"),
    )


class HarnessMessage(Base):
    __tablename__ = "harness_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(32), ForeignKey("harness_sessions.id", ondelete="CASCADE"), nullable=False)
    role = Column(String(16), nullable=False, default="user")
    content = Column(Text, nullable=False, default="")
    consumed_seq = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)

    __table_args__ = (Index("ix_harness_messages_session", "session_id", "id"),)


class AgentEvent(Base):
    __tablename__ = "harness_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(32), ForeignKey("harness_sessions.id", ondelete="CASCADE"), nullable=False)
    seq = Column(Integer, nullable=False)
    type = Column(String(32), nullable=False)
    payload = Column(JSON, nullable=False, default=dict)
    summary = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)

    __table_args__ = (
        UniqueConstraint("session_id", "seq", name="uq_harness_events_session_seq"),
        Index("ix_harness_events_session_seq", "session_id", "seq"),
    )


class AgentApproval(Base):
    __tablename__ = "harness_approvals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(32), ForeignKey("harness_sessions.id", ondelete="CASCADE"), nullable=False)
    event_seq = Column(Integer, nullable=False, default=0)
    tool_name = Column(String(64), nullable=False)
    arguments = Column(JSON, nullable=False, default=dict)
    status = Column(String(16), nullable=False, default="pending")
    decided_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    comment = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)
    decided_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_harness_approvals_session_status", "session_id", "status"),
        Index("ix_harness_approvals_status", "status"),
    )


class AgentArtifact(Base):
    __tablename__ = "harness_artifacts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(32), ForeignKey("harness_sessions.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(24), nullable=False, default="file")
    name = Column(String(255), nullable=False, default="")
    path = Column(Text, nullable=True)
    meta = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)

    __table_args__ = (Index("ix_harness_artifacts_session", "session_id"),)
