"""051 Phase 3：分片参数契约（校验先于客户端在线检查）。"""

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
        project_id=sample_project["id"], name="分片校验用例",
        project_case_number=1, case_kind="api",
    )
    db.add(case)
    await db.commit()
    await db.refresh(case)
    return case


@pytest.mark.parametrize("payload,status", [
    ({"shard_agents": ["a"]}, 422),
    ({"shard_agents": ["a", "a"]}, 422),
    ({"shard_count": 1}, 422),
    ({"shard_agents": ["a", "b"], "shard_count": 3}, 422),
])
def test_shard_param_errors(client, admin_cookies, api_case, payload, status):
    body = {"case_ids": [api_case.id], **payload}
    resp = client.post("/api/testcases/batch-run", json=body)
    assert resp.status_code == status, resp.text
    assert "分片" in resp.json()["detail"] or "shard" in resp.json()["detail"]


def test_shard_rejects_init_cases(client, admin_cookies, api_case):
    resp = client.post(
        "/api/testcases/batch-run",
        json={
            "case_ids": [api_case.id],
            "shard_agents": ["a", "b"],
            "init_case_ids": [api_case.id],
        },
    )
    assert resp.status_code == 400
    assert "初始化" in resp.json()["detail"]
