"""054：视觉回归基线/像素对比单测。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
import pytest_asyncio
from PIL import Image

from app.models.auth import User
from app.models.batch import RunBatch, RunLog, TestRun
from app.models.project import Project
from app.models.testcase import TestCase
from app.services import visual_regression as svc


@pytest_asyncio.fixture
async def db():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.db_models  # noqa: F401
    from app.database import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


def _png(path, color=(255, 255, 255), box=None):
    im = Image.new("RGB", (40, 30), color)
    if box:
        for x in range(box[0], box[2]):
            for y in range(box[1], box[3]):
                im.putpixel((x, y), (0, 0, 0))
    im.save(path)
    return path


@pytest.mark.asyncio
async def test_compare_identical_and_changed(tmp_path):
    a = _png(tmp_path / "a.png")
    b = _png(tmp_path / "b.png")
    same = svc.compare_images(a, b)
    assert same["ratio"] == 0.0
    c = _png(tmp_path / "c.png", box=(0, 0, 20, 30))  # 一半变成黑色
    diff = svc.compare_images(c, a)
    assert diff["ratio"] > 0.4


@pytest.mark.asyncio
async def test_baseline_and_auto_compare(db, tmp_path):
    project = Project(name="视觉项目")
    db.add(project)
    await db.flush()
    user = User(username="v", password_hash="x", role="admin", status="active")
    db.add(user)
    await db.flush()
    case = TestCase(project_id=project.id, name="视觉用例", project_case_number=1)
    db.add(case)
    await db.flush()
    batch = RunBatch(project_id=project.id, name="b", total_cases=1)
    db.add(batch)
    await db.flush()
    run = TestRun(case_id=case.id, batch_id=batch.id, status="passed")
    db.add(run)
    await db.flush()
    shot = _png(tmp_path / "shot.png")
    db.add(RunLog(run_id=run.id, level="INFO", message="observe", screenshot_path=str(shot)))
    await db.commit()

    info = await svc.establish_baseline(db, case_id=case.id, project_id=project.id,
                                        run_id=run.id, user_id=user.id)
    assert info["baseline_id"] and info["width"] == 40
    assert svc.resolve_image(info["image_path"]) is not None

    result = await svc.maybe_compare_run(db, run)
    assert result and result["ratio"] == 0.0 and result["passed"] is True

    # 换一张明显不同的截图 → 超阈值
    run2 = TestRun(case_id=case.id, batch_id=batch.id, status="passed")
    db.add(run2)
    await db.flush()
    db.add(RunLog(run_id=run2.id, level="INFO", message="observe",
                  screenshot_path=str(_png(tmp_path / "shot2.png", box=(0, 0, 20, 30)))))
    await db.commit()
    result2 = await svc.maybe_compare_run(db, run2)
    assert result2 and result2["passed"] is False and result2["ratio"] > 0.4


@pytest.mark.asyncio
async def test_no_baseline_is_silent(db):
    run = SimpleNamespace(id=1, case_id=999)
    assert await svc.maybe_compare_run(db, run) is None


def test_save_diff_image_and_size_mismatch(tmp_path):
    from PIL import Image
    from app.services.visual_regression import compare_images, save_diff_image

    base = tmp_path / "base.png"
    cur = tmp_path / "cur.png"
    Image.new("RGB", (80, 60), (255, 255, 255)).save(base)
    Image.new("RGB", (40, 30), (0, 0, 0)).save(cur)
    result = compare_images(cur, base)
    assert result["size_mismatch"] is True
    assert result["ratio"] > 0.9
    out = tmp_path / "visual_diff.png"
    save_diff_image(cur, base, out)
    assert out.exists() and out.stat().st_size > 0


@pytest.mark.asyncio
async def test_resolve_threshold_prefers_project(monkeypatch):
    from app.services import visual_regression as svc

    class _DB:
        async def get(self, model, pk):
            class _P:
                visual_diff_threshold = 0.1
            return _P()

    value, source = await svc.resolve_threshold(_DB(), 47)
    assert (value, source) == (0.1, "project")

    class _DB2:
        async def get(self, model, pk):
            class _P:
                visual_diff_threshold = None
            return _P()

    value, source = await svc.resolve_threshold(_DB2(), 47)
    assert source == "global" and 0 < value <= 1
