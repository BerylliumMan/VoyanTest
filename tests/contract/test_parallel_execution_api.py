"""051：并发度参数契约（本地 sqlite，不触发真实执行）。"""

from __future__ import annotations

import pytest
import pytest_asyncio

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
async def api_case(db, sample_project):
    case = db_models.TestCase(
        project_id=sample_project["id"],
        name="并发校验用例",
        project_case_number=1,
        case_kind="api",
    )
    db.add(case)
    await db.commit()
    await db.refresh(case)
    return case


@pytest.mark.parametrize("bad", [0, 33, -1])
def test_concurrency_out_of_range(client, admin_cookies, api_case, bad):
    resp = client.post(
        "/api/testcases/batch-run",
        json={"case_ids": [api_case.id], "concurrency": bad},
    )
    assert resp.status_code == 422
    assert "concurrency" in resp.json()["detail"]


def test_concurrency_type_invalid(client, admin_cookies, api_case):
    resp = client.post(
        "/api/testcases/batch-run",
        json={"case_ids": [api_case.id], "concurrency": 2.5},
    )
    assert resp.status_code == 422


@pytest.mark.parametrize("bad", [0, 9, -1])
def test_ui_workers_out_of_range(client, admin_cookies, api_case, bad):
    resp = client.post(
        "/api/testcases/batch-run",
        json={"case_ids": [api_case.id], "ui_workers": bad},
    )
    assert resp.status_code == 422
    assert "ui_workers" in resp.json()["detail"]


def test_ui_workers_type_invalid(client, admin_cookies, api_case):
    resp = client.post(
        "/api/testcases/batch-run",
        json={"case_ids": [api_case.id], "ui_workers": 2.5},
    )
    assert resp.status_code == 422
