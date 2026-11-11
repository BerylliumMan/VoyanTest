"""054：视觉回归 API 契约。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
import pytest_asyncio
from PIL import Image

from app import db_models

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


@pytest_asyncio.fixture
async def visual_data(db, tmp_path):
    project = db_models.Project(name="视觉API项目")
    db.add(project)
    await db.flush()
    case = db_models.TestCase(project_id=project.id, name="视觉API用例", project_case_number=1)
    db.add(case)
    await db.flush()
    shot = tmp_path / "run.png"
    Image.new("RGB", (32, 24), (200, 200, 200)).save(shot)
    run = db_models.TestRun(case_id=case.id, status="passed")
    db.add(run)
    await db.flush()
    db.add(db_models.RunLog(run_id=run.id, level="INFO", message="observe", screenshot_path=str(shot)))
    await db.commit()
    return SimpleNamespace(project=project, case=case, run=run, shot=shot)


def test_baseline_roundtrip(client, admin_cookies, visual_data):
    resp = client.get(f"/api/visual/cases/{visual_data.case.id}/baseline", cookies=admin_cookies)
    assert resp.status_code == 404
    resp = client.post(f"/api/visual/cases/{visual_data.case.id}/baseline",
                       json={"run_id": visual_data.run.id}, cookies=admin_cookies)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["baseline_id"] and body["width"] == 32
    resp = client.get(f"/api/visual/cases/{visual_data.case.id}/baseline", cookies=admin_cookies)
    assert resp.status_code == 200
    resp = client.get(f"/api/visual/runs/{visual_data.run.id}", cookies=admin_cookies)
    assert resp.status_code == 200 and "visual_diff" in resp.json()


def test_baseline_run_mismatch(client, admin_cookies, visual_data):
    resp = client.post(f"/api/visual/cases/{visual_data.case.id}/baseline",
                       json={"run_id": 999999}, cookies=admin_cookies)
    assert resp.status_code == 400
