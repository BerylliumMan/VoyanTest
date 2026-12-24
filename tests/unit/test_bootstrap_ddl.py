"""094：启动 DDL 从 app.main 抽取到 app.bootstrap.ddl 的回归测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.bootstrap import ddl as ddl_mod


class _FakeConn:
    def __init__(self, engine):
        self._engine = engine

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def execution_options(self, **kwargs):
        self._engine.options.append(kwargs)
        return self

    async def execute(self, stmt):
        sql = str(stmt)
        self._engine.statements.append(sql)
        if self._engine.raise_on_sql and not sql.startswith("SET "):
            raise RuntimeError(self._engine.raise_on_sql)
        return None


class _FakeEngine:
    def __init__(self, *, raise_on_sql: str | None = None):
        self.statements: list[str] = []
        self.options: list[dict] = []
        self.raise_on_sql = raise_on_sql
        self.connects = 0

    def connect(self):
        self.connects += 1
        return _FakeConn(self)


@pytest.mark.asyncio
async def test_apply_startup_ddl_runs_all_statements(monkeypatch):
    import app.database as db_mod

    monkeypatch.setattr(db_mod, "AsyncSessionLocal", None)
    engine = _FakeEngine()
    await ddl_mod.apply_startup_ddl(engine)

    # 每个 DDL 前都设置 lock_timeout / statement_timeout
    assert engine.options and engine.options[0] == {"isolation_level": "AUTOCOMMIT"}
    lock_sets = [s for s in engine.statements if "SET lock_timeout" in s]
    stmt_sets = [s for s in engine.statements if "SET statement_timeout" in s]
    assert len(lock_sets) >= 50
    assert len(lock_sets) == len(stmt_sets)

    joined = "\n".join(engine.statements)
    # 关键迁移仍在
    assert "ALTER TABLE users ADD COLUMN IF NOT EXISTS nickname" in joined
    assert "CREATE TABLE IF NOT EXISTS harness_sessions" in joined
    assert "CREATE TABLE IF NOT EXISTS harness_insights" in joined
    assert "CREATE TABLE IF NOT EXISTS harness_changes" in joined
    assert "ALTER TABLE harness_sessions ADD COLUMN IF NOT EXISTS surface" in joined
    assert "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS share_token" in joined
    assert "finalized_at" in joined
    assert "ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS finalized_at" in joined
    assert "CREATE INDEX IF NOT EXISTS" in joined
    assert "CREATE TABLE IF NOT EXISTS prompt_templates" in joined
    assert "CREATE TABLE IF NOT EXISTS agent_definitions" in joined
    # 161 条走 _ddl（每条一次 connect），另有 2 条直接建表（prompt_templates/agent_definitions）
    assert engine.connects == len(lock_sets) + 2


@pytest.mark.asyncio
async def test_apply_startup_ddl_lock_timeout_does_not_break_startup(monkeypatch, caplog):
    import app.database as db_mod

    monkeypatch.setattr(db_mod, "AsyncSessionLocal", None)
    engine = _FakeEngine(raise_on_sql="canceling statement due to lock timeout")
    await ddl_mod.apply_startup_ddl(engine)  # 不应抛出
    assert engine.connects > 0
    assert any("锁等待超时被跳过" in r.message or "锁等待超时被跳过" in r.getMessage() for r in caplog.records)


def test_main_delegates_ddl_to_bootstrap():
    main_src = Path("app/main.py").read_text(encoding="utf-8")
    assert "from app.bootstrap.ddl import apply_startup_ddl" in main_src
    assert "await apply_startup_ddl(engine)" in main_src
    # DDL 细节已迁出 main
    assert "_STARTUP_DDL_LOCK_TIMEOUT_MS" not in main_src
    assert "finalized_at" not in main_src
    # main 只保留启动编排（抽取前约 2000 行）
    assert len(main_src.splitlines()) < 1500


def test_bootstrap_module_exports_apply():
    assert callable(ddl_mod.apply_startup_ddl)
    assert ddl_mod.__doc__ and "094" in ddl_mod.__doc__
