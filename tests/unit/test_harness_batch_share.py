"""098 批次报告分享：上下文、HTML/PDF、token 幂等、公开只读访问与权限。"""

from __future__ import annotations

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.database  # noqa: F401
import app.db_models  # noqa: F401
from app.database import Base
from app.db_models import Project, RunBatch, TestCase, TestRun, User
from app.routers.agent_harness_router import _share_context, public_share, public_share_pdf
from app.services import harness_report as report_svc
from app.services.harness_insights import share_report
from app.services.harness_reports import build_batch_context, generate_pdf, render_report_html


@pytest_asyncio.fixture
async def share_env(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(app.database, "AsyncSessionLocal", maker)
    async with maker() as db:
        p1 = Project(name="分享项目一", base_url="http://127.0.0.1:8002")
        p2 = Project(name="分享项目二", base_url="http://127.0.0.1:8002")
        db.add_all([p1, p2])
        await db.flush()
        admin = User(username="share-admin", password_hash="x", role="admin", status="active")
        outsider = User(username="share-outsider", password_hash="x", role="tester", status="active", project_ids=[p2.id])
        db.add_all([admin, outsider])
        await db.flush()
        case_ui = TestCase(project_id=p1.id, project_case_number=1, name="登录表单", case_kind="ui")
        case_api = TestCase(project_id=p1.id, project_case_number=2, name="健康检查", case_kind="api")
        db.add_all([case_ui, case_api])
        await db.flush()
        batch = RunBatch(
            project_id=p1.id,
            name="批次 #901 · 冒烟",
            status="failed",
            total_cases=2,
            passed=0,
            failed=2,
            failure_summary={"env": 1, "assertion": 1},
        )
        db.add(batch)
        await db.flush()
        ui_run = TestRun(
            case_id=case_ui.id,
            batch_id=batch.id,
            status="failed",
            failure_kind="assertion",
            failure_reason="断言失败: 期望 equals 200，实际为 401（登录态过期）",
            duration=1200,
        )
        api_run = TestRun(
            case_id=case_api.id,
            batch_id=batch.id,
            status="failed",
            failure_kind="env",
            failure_reason="连接失败 (ConnectError) 127.0.0.1:9",
            duration=300,
        )
        db.add_all([ui_run, api_run])
        await db.commit()
        ids = {
            "p1": p1.id,
            "p2": p2.id,
            "admin": admin.id,
            "outsider": outsider.id,
            "batch": batch.id,
            "ui_run": ui_run.id,
            "api_run": api_run.id,
        }
    yield {"maker": maker, "ids": ids}
    await engine.dispose()


@pytest.mark.asyncio
async def test_batch_context_and_html_pdf(share_env):
    ids = share_env["ids"]
    async with share_env["maker"]() as db:
        ctx = await build_batch_context(db, ids["batch"], user=None)
        assert ctx["kind"] == "batch"
        assert ctx["batch_id"] == ids["batch"]
        assert ctx["title"] == "批次 #901 · 冒烟"
        assert "分享项目一" in ctx["goal"]
        assert ctx["status_label"] == "失败"
        assert ctx["total_cases"] == 2
        assert ctx["failure_summary"] == {"env": 1, "assertion": 1}
        assert "环境 1" in ctx["failure_kinds"] and "断言 1" in ctx["failure_kinds"]
        assert {r["run_id"] for r in ctx["failed_runs"]} == {ids["ui_run"], ids["api_run"]}
        by_run = {r["run_id"]: r for r in ctx["runs"]}
        assert by_run[ids["ui_run"]]["case_name"] == "登录表单"
        assert by_run[ids["ui_run"]]["failure_kind_label"] == "断言"
        assert by_run[ids["api_run"]]["case_name"] == "健康检查"
        assert "连接失败" in by_run[ids["api_run"]]["failure_reason"]

        html = render_report_html(ctx)
        assert "<!DOCTYPE html" in html.lower() or "<html" in html.lower()
        assert "批次 #901 · 冒烟" in html
        assert "登录表单" in html
        assert "断言失败" in html
        assert "连接失败" in html
        assert "环境 1" in html or "断言 1" in html

        pdf = generate_pdf(ctx)
        assert pdf.startswith(b"%PDF")
        assert len(pdf) > 1200


@pytest.mark.asyncio
async def test_batch_share_token_idempotent_and_public_routes(share_env):
    ids = share_env["ids"]
    async with share_env["maker"]() as db:
        admin = await db.get(User, ids["admin"])
        batch = await db.get(RunBatch, ids["batch"])
        assert batch.share_token is None
        token = await report_svc.get_or_create_share_token(db, batch=batch)
        assert token and len(token) == 24
        first_created = batch.share_created_at
        assert first_created is not None
        again = await report_svc.get_or_create_share_token(db, batch=batch)
        assert again == token
        assert batch.share_created_at == first_created

        ctx = await _share_context(db, token)
        assert ctx["kind"] == "batch" and ctx["batch_id"] == ids["batch"]

        html_resp = await public_share(token, db=db)
        assert html_resp.status_code == 200
        body = bytes(html_resp.body).decode("utf-8")
        assert "批次 #901 · 冒烟" in body and "登录表单" in body

        pdf_resp = await public_share_pdf(token, db=db)
        assert pdf_resp.status_code == 200
        assert pdf_resp.media_type == "application/pdf"
        assert bytes(pdf_resp.body).startswith(b"%PDF")
        assert "inline;" in pdf_resp.headers.get("content-disposition", "")

        with pytest.raises(HTTPException) as exc:
            await _share_context(db, "missing-token")
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc2:
            await _share_context(db, "")
        assert exc2.value.status_code == 404

        # 权限：跨项目用户看不到批次上下文
        outsider = await db.get(User, ids["outsider"])
        with pytest.raises(HTTPException) as exc3:
            await build_batch_context(db, ids["batch"], user=outsider)
        assert exc3.value.status_code == 404

        # 写动作：分享（幂等 token）并落 HarnessChange
        result = await share_report(db, admin, batch_id=ids["batch"], session_id=None)
        assert result["ok"] is True
        assert result["token"] == token
        assert result["url"] == f"/api/harness/share/{token}"
        assert result["pdf_url"] == f"/api/harness/share/{token}/pdf"
        assert "只读分享链接" in result["summary"]
