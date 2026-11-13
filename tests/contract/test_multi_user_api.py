"""061：生成会话归属与生成并发上限契约。"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from app import db_models
from app.auth import hash_password
from app.gen.models import AnalysisSession
from app.routers.gen import state


@pytest_asyncio.fixture
async def two_users(db):
    suffix = uuid.uuid4().hex[:8]
    users = []
    for prefix in ("gen-owner", "gen-other"):
        user = db_models.User(
            username=f"{prefix}-{suffix}",
            password_hash=hash_password("Multi@2024"),
            role="user",
            status="active",
            must_change_password=False,
            project_ids=[],
        )
        db.add(user)
        users.append(user)
    await db.commit()
    for user in users:
        await db.refresh(user)
    return users


def _login(client, username: str):
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": "Multi@2024"},
    )
    assert resp.status_code == 200, resp.text
    return resp.cookies


@pytest.fixture(autouse=True)
def _clean(db):
    state._sessions.clear()
    state._active_per_user.clear()
    state._active_global = 0
    yield
    state._sessions.clear()
    state._active_per_user.clear()
    state._active_global = 0


def test_gen_session_cross_user_404(client, db, two_users):
    owner, other = two_users
    sid = "session-owned-by-a"
    state._sessions[sid] = AnalysisSession(
        session_id=sid, filename="a.md", status="completed", user_id=owner.id
    )

    other_cookies = _login(client, other.username)
    for path in (f"/api/gen/status/{sid}", f"/api/gen/preview/{sid}"):
        resp = client.get(path, cookies=other_cookies)
        assert resp.status_code == 404, (path, resp.status_code, resp.text)

    owner_cookies = _login(client, owner.username)
    resp = client.get(f"/api/gen/status/{sid}", cookies=owner_cookies)
    assert resp.status_code == 200, resp.text


def test_gen_upload_per_user_limit_429(client, db, two_users):
    user = two_users[0]
    cookies = _login(client, user.username)
    state._active_per_user[user.id] = 2
    state._active_global = 2
    resp = client.post(
        "/api/gen/upload",
        files={"files": ("a.md", b"# hello", "text/markdown")},
        data={"project_description": "x"},
        cookies=cookies,
    )
    assert resp.status_code == 429, resp.text
    assert "生成并发已达上限" in resp.text
