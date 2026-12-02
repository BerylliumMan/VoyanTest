"""076：浏览器矩阵 / 设备仿真契约测试。"""

from __future__ import annotations

import pytest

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


def test_invalid_browser_and_device(client, admin_cookies, sample_project):
    pid = sample_project["id"]
    r = client.post(
        "/api/testcases/batch-run",
        json={"case_ids": [1], "project_id": pid, "browser": "opera"},
        cookies=admin_cookies,
    )
    assert r.status_code in (404, 422)
    if r.status_code == 422:
        assert "browser" in r.text


def test_device_preset_validation(client, admin_cookies):
    r = client.post(
        "/api/testcases/batch-run",
        json={"case_ids": [1], "device_profile": {"preset": "unknown_device"}},
        cookies=admin_cookies,
    )
    assert r.status_code in (404, 422)
    if r.status_code == 422:
        assert "设备" in r.text
