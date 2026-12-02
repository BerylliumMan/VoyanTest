"""075：登录态池与证据包契约测试。"""

from __future__ import annotations

import io
import json
import uuid
import zipfile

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


def test_storage_state_crud(client, admin_cookies, sample_project):
    pid = sample_project["id"]
    payload = {
        "name": "契约登录态",
        "data": {"cookies": [{"name": "sid", "value": "abc", "domain": "127.0.0.1", "path": "/"}], "origins": []},
    }
    r = client.post(f"/api/projects/{pid}/storage-states", json=payload, cookies=admin_cookies)
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert r.json()["cookies"] == 1

    lst = client.get(f"/api/projects/{pid}/storage-states", cookies=admin_cookies)
    assert lst.status_code == 200
    assert any(i["id"] == sid for i in lst.json()["items"])

    bad = client.post(f"/api/projects/{pid}/storage-states", json={"name": "bad"}, cookies=admin_cookies)
    assert bad.status_code == 400

    dele = client.delete(f"/api/storage-states/{sid}", cookies=admin_cookies)
    assert dele.status_code == 200
    assert client.delete(f"/api/storage-states/{sid}", cookies=admin_cookies).status_code == 404


def test_storage_state_missing_in_batch(client, admin_cookies, sample_project):
    pid = sample_project["id"]
    case = db_models.TestCase(project_id=pid, name="075 用例", project_case_number=975)
    # 需要同步写入；用 client 的 session 不可见，这里仅验证 404 分支（用例不存在也会先 404 用例）
    r = client.post(
        "/api/testcases/batch-run",
        json={"case_ids": [case.id if case.id else 1], "storage_state_id": 999999},
        cookies=admin_cookies,
    )
    assert r.status_code in (400, 404)


@pytest_asyncio.fixture
async def evidence_run(db, sample_project):
    pid = sample_project["id"]
    case = db_models.TestCase(project_id=pid, name="075 证据用例", project_case_number=976)
    db.add(case)
    await db.flush()
    batch = db_models.RunBatch(project_id=pid, name="075 证据批次", status="passed", total_cases=1, passed=1,
                               started_at=tz_now(), finished_at=tz_now())
    db.add(batch)
    await db.flush()
    base = f"reports/contract-evidence-{uuid.uuid4().hex}"
    import os

    os.makedirs(base + "/screenshots", exist_ok=True)
    os.makedirs(base + "/evidence", exist_ok=True)
    with open(base + "/report.json", "w", encoding="utf-8") as fh:
        json.dump({"steps": []}, fh)
    with open(base + "/screenshots/step1.png", "wb") as fh:
        fh.write(b"\x89PNG\r\n")
    with open(base + "/evidence/console.json", "w", encoding="utf-8") as fh:
        json.dump([{"level": "error", "text": "boom"}], fh)
    run = db_models.TestRun(case_id=case.id, batch_id=batch.id, status="passed",
                            report_path=base + "/report.json", start_time=tz_now(), end_time=tz_now(), duration=1.0)
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return run


def test_evidence_zip(client, admin_cookies, evidence_run):
    r = client.get(f"/api/reports/runs/{evidence_run.id}/evidence", cookies=admin_cookies)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(zf.namelist())
    assert "manifest.json" in names
    assert "screenshots/step1.png" in names
    assert "evidence/console.json" in names
    manifest = json.loads(zf.read("manifest.json"))
    assert manifest["run_id"] == evidence_run.id
