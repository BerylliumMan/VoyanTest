"""052：失败自愈 API 契约测试（本地 sqlite，不真正启动重跑）。"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio

from app import db_models
from app.tz import now as tz_now

pytestmark = pytest.mark.contract


@pytest.fixture(autouse=True)
def _mark_db_ready(db):
    import app.database as db_mod

    previous = db_mod.AsyncSessionLocal
    wrapper = db_mod._LazySessionMaker()
    wrapper.configure(previous)
    db_mod.AsyncSessionLocal = wrapper
    yield
    db_mod.AsyncSessionLocal = previous


def _report_file() -> str:
    name = f"reports/contract-self-heal-{uuid.uuid4().hex}.json"
    with open(name, "w", encoding="utf-8") as fh:
        json.dump(
            {"steps": [{"step_order": 1, "success": False, "error": "element not found"}]},
            fh,
        )
    return name


@pytest_asyncio.fixture
async def heal_data(db, sample_project):
    project_id = sample_project["id"]
    case = db_models.TestCase(project_id=project_id, name="自愈契约用例", project_case_number=901)
    db.add(case)
    await db.flush()
    step = db_models.TestStep(
        case_id=case.id,
        step_order=1,
        description="点击登录",
        learned_locator={"name": "登录", "role": "button"},
    )
    batch = db_models.RunBatch(
        project_id=project_id,
        name="自愈契约批次",
        status="failed",
        total_cases=1,
        failed=1,
        started_at=tz_now(),
        finished_at=tz_now(),
    )
    db.add_all([step, batch])
    await db.flush()
    run = db_models.TestRun(
        case_id=case.id,
        batch_id=batch.id,
        status="failed",
        failure_kind="locator",
        failure_reason="元素定位失败",
        report_path=_report_file(),
        start_time=tz_now(),
        end_time=tz_now(),
        duration=1.0,
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return SimpleNamespace(batch=batch, run=run, step=step, case=case)


def test_analyze_and_manual_heal(client, admin_cookies, heal_data, monkeypatch):
    import app.services.self_heal as heal_mod

    async def fake_rerun(db, batch, **kwargs):
        return {"batch": SimpleNamespace(id=901), "total": 1, "case_ids": []}

    monkeypatch.setattr(heal_mod, "create_rerun_batch", fake_rerun)

    resp = client.get(f"/api/reports/runs/{heal_data.run.id}/self-heal", cookies=admin_cookies)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["can_auto_heal"] is True
    assert body["candidates"][0]["step_order"] == 1

    resp = client.post(f"/api/reports/runs/{heal_data.run.id}/self-heal", cookies=admin_cookies)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["cleared"] == 1
    assert body["retry_batch_id"]


def test_manual_heal_conflict_without_locator(client, admin_cookies, heal_data):
    heal_data.run.failure_kind = "assertion"
    resp = client.post(f"/api/reports/runs/{heal_data.run.id}/self-heal", cookies=admin_cookies)
    assert resp.status_code == 409
    assert "定位器" in resp.json()["detail"] or "自愈" in resp.json()["detail"]
