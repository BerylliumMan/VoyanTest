"""098 Harness 全域化：模型字段、DDL 与静态契约。"""

from __future__ import annotations

from app.bootstrap import ddl as ddl_mod
from app.models.agent_harness import (
    AgentProfile,
    AgentSession,
    HarnessChange,
    HarnessInsight,
)
from app.models.batch import RunBatch


def test_agent_session_has_surface_and_context():
    cols = AgentSession.__table__.columns
    assert "surface" in cols
    assert "context" in cols
    assert cols["surface"].nullable is False


def test_harness_insight_columns_and_unique_scope():
    cols = HarnessInsight.__table__.columns
    for name in (
        "id", "project_id", "surface", "entity_id", "kind", "content",
        "source", "model", "generated_at", "expires_at", "created_at",
    ):
        assert name in cols, name
    assert HarnessInsight.__tablename__ == "harness_insights"
    names = {c.name for c in HarnessInsight.__table__.constraints if c.name}
    assert "uq_harness_insights_scope" in names
    index_cols = {tuple(c.name for c in i.columns) for i in HarnessInsight.__table__.indexes}
    assert ("project_id", "surface", "created_at") in index_cols


def test_harness_change_columns_and_indexes():
    cols = HarnessChange.__table__.columns
    for name in (
        "id", "project_id", "entity_type", "entity_id", "action",
        "session_id", "summary", "before", "after", "created_at",
    ):
        assert name in cols, name
    index_cols = {tuple(c.name for c in i.columns) for i in HarnessChange.__table__.indexes}
    assert ("entity_type", "entity_id", "created_at") in index_cols
    assert ("project_id", "created_at") in index_cols


def test_run_batch_has_share_fields():
    cols = RunBatch.__table__.columns
    assert "share_token" in cols and "share_created_at" in cols
    index_cols = {tuple(c.name for c in i.columns) for i in RunBatch.__table__.indexes}
    assert ("share_token",) in index_cols


def test_alembic_098_revision_chain():
    from pathlib import Path

    text = Path("alembic/versions/098_harness_native.py").read_text(encoding="utf-8")
    assert 'revision = "098_harness_native"' in text
    assert 'down_revision = "094_batch_lifecycle"' in text
    assert "harness_insights" in text and "harness_changes" in text
    assert "share_token" in text and "surface" in text


def test_ddl_contains_098_schema():
    # 直接从 DDL 源读取断言文本，避免重复执行全部启动 DDL。
    src = open(ddl_mod.__file__, encoding="utf-8").read()
    for needle in (
        "harness_insights",
        "harness_changes",
        "ALTER TABLE harness_sessions ADD COLUMN IF NOT EXISTS surface",
        "ADD COLUMN IF NOT EXISTS context",
        "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS share_token",
        "ix_run_batches_share_token",
    ):
        assert needle in src, needle


def test_profile_seed_contracts():
    from core.agent_harness.config import BUILTIN_PROFILES, PLATFORM_ADMIN_TOOLS

    by_name = {p["name"]: p for p in BUILTIN_PROFILES}
    assert "platform-admin" in by_name
    admin = by_name["platform-admin"]
    assert set(PLATFORM_ADMIN_TOOLS).issubset(set(admin["tool_allowlist"]))
    for name in (
        "platform_case_create", "platform_case_update", "platform_case_delete",
        "platform_execution_plan", "platform_execution_start",
        "platform_report_analyze", "platform_settings_overview",
        "platform_settings_update_ai", "platform_profile_update",
        "platform_worker_status", "knowledge_add",
    ):
        assert name in admin["tool_allowlist"], name
    engineer = by_name["test-engineer"]
    assert "platform_case_create" in engineer["tool_allowlist"]
    assert "platform_case_update" in engineer["tool_allowlist"]
    assert "platform_execution_start" in engineer["tool_allowlist"]
    assert "platform_report_to_case" in engineer["tool_allowlist"]
    assert "platform_settings_update_ai" not in engineer["tool_allowlist"]
    assert "knowledge_add" in engineer["tool_allowlist"]
