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
    # 097：协作团队 / 固化用例 / 只读分享
    team_id = Column(String(32), nullable=True)
    solidified_case_id = Column(Integer, nullable=True)
    share_token = Column(String(64), nullable=True)
    share_created_at = Column(DateTime(timezone=True), nullable=True)
    # 098：Harness 全域化 —— 入口域与白名单上下文（≤8KB）
    surface = Column(String(16), nullable=False, default="tasks")
    context = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=tz_now, onupdate=tz_now)

    __table_args__ = (
        Index("ix_harness_sessions_project_status", "project_id", "status"),
        Index("ix_harness_sessions_owner_heartbeat", "owner_worker_id", "heartbeat_at"),
        Index("ix_harness_sessions_team", "team_id"),
        Index("ix_harness_sessions_share_token", "share_token", unique=True),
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


class HarnessTeam(Base):
    """097：多 Agent 协作任务（规划 → 并发子任务 → 审阅）。"""

    __tablename__ = "harness_teams"

    id = Column(String(32), primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    title = Column(String(200), nullable=False, default="")
    goal = Column(Text, nullable=False, default="")
    status = Column(String(24), nullable=False, default="queued")
    max_parallel = Column(Integer, nullable=False, default=2)
    worker_profile_id = Column(Integer, ForeignKey("harness_profiles.id", ondelete="SET NULL"), nullable=True)
    reviewer_profile_id = Column(Integer, ForeignKey("harness_profiles.id", ondelete="SET NULL"), nullable=True)
    reviewer_verdict = Column(String(32), nullable=True)
    summary = Column(Text, nullable=True)
    report_path = Column(Text, nullable=True)
    share_token = Column(String(64), nullable=True)
    share_created_at = Column(DateTime(timezone=True), nullable=True)
    error = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=tz_now, onupdate=tz_now)

    __table_args__ = (
        Index("ix_harness_teams_project_status", "project_id", "status"),
        Index("ix_harness_teams_created", "created_by", "created_at"),
        Index("ix_harness_teams_share_token", "share_token", unique=True),
    )


class HarnessTeamTask(Base):
    __tablename__ = "harness_team_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    team_id = Column(String(32), ForeignKey("harness_teams.id", ondelete="CASCADE"), nullable=False)
    seq = Column(Integer, nullable=False, default=1)
    title = Column(String(200), nullable=False, default="")
    goal = Column(Text, nullable=False, default="")
    profile_id = Column(Integer, ForeignKey("harness_profiles.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(16), nullable=False, default="queued")
    session_id = Column(String(32), nullable=True)
    result_summary = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)

    __table_args__ = (
        UniqueConstraint("team_id", "seq", name="uq_harness_team_tasks_team_seq"),
        Index("ix_harness_team_tasks_team", "team_id", "seq"),
        Index("ix_harness_team_tasks_status", "status"),
    )


class HarnessTeamEvent(Base):
    __tablename__ = "harness_team_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    team_id = Column(String(32), ForeignKey("harness_teams.id", ondelete="CASCADE"), nullable=False)
    seq = Column(Integer, nullable=False)
    type = Column(String(32), nullable=False)
    payload = Column(JSON, nullable=False, default=dict)
    summary = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)

    __table_args__ = (
        UniqueConstraint("team_id", "seq", name="uq_harness_team_events_team_seq"),
        Index("ix_harness_team_events_team", "team_id", "seq"),
    )


class HarnessKnowledge(Base):
    """097：Harness 项目知识（自动沉淀 + 人工维护）。"""

    __tablename__ = "harness_knowledge"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True)
    title = Column(String(200), nullable=False, default="")
    content = Column(Text, nullable=False, default="")
    tags = Column(String(200), nullable=False, default="")
    source_session_id = Column(String(32), nullable=True)
    source_team_id = Column(String(32), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    use_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=tz_now, onupdate=tz_now)

    __table_args__ = (
        Index("ix_harness_knowledge_project", "project_id", "created_at"),
        Index("ix_harness_knowledge_source", "source_session_id"),
        Index("ix_harness_knowledge_team", "source_team_id"),
    )


class HarnessInsight(Base):
    """098：页面 AI 摘要与报告分析的只读缓存（project_id=0 表示全局设置域）。"""

    __tablename__ = "harness_insights"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, nullable=False, default=0)
    surface = Column(String(16), nullable=False, default="tasks")
    entity_id = Column(String(64), nullable=False, default="")
    kind = Column(String(32), nullable=False, default="digest")
    content = Column(JSON, nullable=False, default=dict)
    source = Column(String(16), nullable=False, default="rule")
    model = Column(String(128), nullable=True)
    generated_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)

    __table_args__ = (
        UniqueConstraint("project_id", "surface", "entity_id", "kind", name="uq_harness_insights_scope"),
        Index("ix_harness_insights_project_surface", "project_id", "surface", "created_at"),
    )


class HarnessChange(Base):
    """098：Harness 写入变更记录（来源徽标 / Before-After / 审计）。"""

    __tablename__ = "harness_changes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, nullable=True)
    entity_type = Column(String(32), nullable=False, default="")
    entity_id = Column(String(64), nullable=False, default="")
    action = Column(String(32), nullable=False, default="update")
    session_id = Column(String(32), nullable=True)
    summary = Column(Text, nullable=False, default="")
    before = Column(JSON, nullable=True)
    after = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=tz_now)

    __table_args__ = (
        Index("ix_harness_changes_entity", "entity_type", "entity_id", "created_at"),
        Index("ix_harness_changes_project", "project_id", "created_at"),
    )
