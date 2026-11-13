import pytest
from fastapi import HTTPException

from app.config import get_settings
from app.services import admission


@pytest.mark.asyncio
async def test_admission_rejects_when_batch_limit(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "max_active_batches", 1)
    monkeypatch.setattr(admission, "_count_active_batches", lambda db: _async(1))
    monkeypatch.setattr(admission, "_requested_kinds", lambda db, ids: _async({"api"}))

    with pytest.raises(HTTPException) as exc:
        await admission.ensure_batch_admission(None, [1])
    assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_admission_rejects_ui_limit(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "max_active_batches", 10)
    monkeypatch.setattr(settings, "max_active_ui_batches", 1)
    monkeypatch.setattr(admission, "_count_active_batches", lambda db: _async(0))
    monkeypatch.setattr(admission, "_count_active_ui_batches", lambda db: _async(1))
    monkeypatch.setattr(admission, "_requested_kinds", lambda db, ids: _async({"functional"}))

    with pytest.raises(HTTPException) as exc:
        await admission.ensure_batch_admission(None, [1])
    assert exc.value.status_code == 429
    assert "UI" in exc.value.detail


@pytest.mark.asyncio
async def test_admission_allows_below_limit(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "max_active_batches", 10)
    monkeypatch.setattr(admission, "_count_active_batches", lambda db: _async(2))
    monkeypatch.setattr(admission, "_requested_kinds", lambda db, ids: _async({"api"}))
    await admission.ensure_batch_admission(None, [1])


async def _async(value):
    return value


@pytest.mark.asyncio
async def test_project_batch_limit(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "max_active_batches", 100)
    monkeypatch.setattr(admission, "_count_active_batches", lambda db: _async(0))
    monkeypatch.setattr(admission, "_requested_kinds", lambda db, ids: _async({"api"}))

    class _DB:
        def __init__(self):
            self.calls = 0

        async def scalar(self, stmt):
            self.calls += 1
            return 1 if self.calls == 1 else 1  # project limit=1, active=1

    with pytest.raises(HTTPException) as exc:
        await admission.ensure_batch_admission(_DB(), [1], project_id=47)
    assert exc.value.status_code == 429
    assert "项目活跃批次" in exc.value.detail
