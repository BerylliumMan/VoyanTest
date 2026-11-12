"""058：schema guard 检测缺表/缺列/缺索引。"""
from __future__ import annotations

import sqlalchemy as sa

from app.db_models import Base
from app.services.schema_guard import inspect_schema, is_clean


def _engine():
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return engine


def test_clean_after_create_all():
    engine = _engine()
    report = inspect_schema(engine)
    assert is_clean(report), report


def test_detects_missing_table():
    engine = _engine()
    with engine.begin() as conn:
        conn.execute(sa.text("DROP TABLE visual_baselines"))
    report = inspect_schema(engine)
    assert "visual_baselines" in report["missing_tables"]
    assert not is_clean(report)


def test_detects_missing_column():
    engine = _engine()
    with engine.begin() as conn:
        conn.execute(sa.text("DROP TABLE comments"))
        conn.execute(sa.text("CREATE TABLE comments (id INTEGER PRIMARY KEY)"))
    report = inspect_schema(engine)
    assert "comments.body" in report["missing_columns"]


def test_detects_missing_index():
    engine = _engine()
    with engine.begin() as conn:
        conn.execute(sa.text("DROP INDEX ix_test_plans_status"))
    report = inspect_schema(engine)
    assert "ix_test_plans_status" in report["missing_indexes"]
