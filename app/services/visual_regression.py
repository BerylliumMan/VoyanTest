"""054 视觉回归：最终页面截图基线 + 像素差异。

设计取舍：
- 基线按用例一张（最终页面），不做逐步骤对比，避免 OTA 截图 turn 语义不稳定。
- 只写 `test_runs.visual_diff` 供报告展示，不改变 run 状态，超阈值仅提示。
- 无截图/无基线时静默跳过，任何异常都不影响执行落库。
"""
from __future__ import annotations

import hashlib
import logging
import shutil
from pathlib import Path

from PIL import Image, ImageChops
from sqlalchemy import select

from app import db_models
from app.config import get_settings

logger = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parents[2]
_BASELINE_DIR = _ROOT / "data" / "visual_baselines"


def resolve_image(path: str | None) -> Path | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_absolute():
        p = _ROOT / p
    return p if p.exists() else None


async def latest_screenshot_path(db, run_id: int) -> str | None:
    row = (select(db_models.RunLog.screenshot_path)
           .where(db_models.RunLog.run_id == run_id,
                  db_models.RunLog.screenshot_path.isnot(None))
           .order_by(db_models.RunLog.id.desc()).limit(1))
    return (await db.execute(row)).scalar_one_or_none()


def compare_images(current: Path, baseline: Path) -> dict:
    """返回 ratio（灰度差 >25 的像素占比）、宽高；尺寸不同先缩放。"""
    with Image.open(current) as im_cur, Image.open(baseline) as im_base:
        cur = im_cur.convert("L")
        base = im_base.convert("L")
        width, height = base.size
        if cur.size != base.size:
            cur = cur.resize((width, height))
        diff = ImageChops.difference(cur, base)
        hist = diff.histogram()
        changed = sum(hist[26:])  # 灰度差 > 25 视为变化，抑制压缩噪声
        total = max(width * height, 1)
        return {"ratio": round(changed / total, 6), "width": width, "height": height}


def image_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


async def get_baseline(db, case_id: int):
    return (await db.execute(
        select(db_models.VisualBaseline).where(db_models.VisualBaseline.case_id == case_id)
    )).scalar_one_or_none()


async def establish_baseline(db, *, case_id: int, project_id: int, run_id: int | None, user_id: int | None) -> dict:
    if run_id is None:
        run = (await db.execute(
            select(db_models.TestRun).where(
                db_models.TestRun.case_id == case_id,
                db_models.TestRun.status == "passed",
            ).order_by(db_models.TestRun.id.desc()).limit(1)
        )).scalar_one_or_none()
    else:
        run = (await db.execute(
            select(db_models.TestRun).where(db_models.TestRun.id == run_id,
                                            db_models.TestRun.case_id == case_id)
        )).scalar_one_or_none()
    if run is None:
        raise ValueError("找不到可用于基线的运行记录")
    shot = await latest_screenshot_path(db, run.id)
    src = resolve_image(shot)
    if src is None:
        raise ValueError("该运行没有页面截图")

    _BASELINE_DIR.mkdir(parents=True, exist_ok=True)
    digest = image_hash(src)
    dest = _BASELINE_DIR / f"case_{case_id}_{digest[:12]}.png"
    if not dest.exists():
        shutil.copy2(src, dest)
    try:
        with Image.open(dest) as im:
            width, height = im.size
    except Exception:
        width = height = None

    row = await get_baseline(db, case_id)
    if row is None:
        row = db_models.VisualBaseline(case_id=case_id, project_id=project_id, image_path=str(dest),
                                       image_hash=digest, width=width, height=height,
                                       created_by=user_id)
        db.add(row)
    else:
        row.image_path = str(dest)
        row.image_hash = digest
        row.width, row.height = width, height
        row.project_id = project_id
    await db.commit()
    await db.refresh(row)
    return {"baseline_id": row.id, "case_id": case_id, "image_path": row.image_path,
            "width": width, "height": height, "image_hash": digest}


async def maybe_compare_run(db, run) -> dict | None:
    """执行落库时调用；仅当有基线+截图时返回结果，其余返回 None。"""
    if not getattr(get_settings(), "visual_regression_enabled", True):
        return None
    if not run.case_id:
        return None
    baseline = await get_baseline(db, run.case_id)
    if baseline is None:
        return None
    shot = await latest_screenshot_path(db, run.id)
    current = resolve_image(shot)
    base = resolve_image(baseline.image_path)
    if current is None or base is None:
        return None
    try:
        result = compare_images(current, base)
    except Exception:
        logger.warning("视觉对比失败 run=%s", run.id, exc_info=True)
        return None
    threshold = float(getattr(get_settings(), "visual_diff_threshold", 0.02))
    return {
        "ratio": result["ratio"],
        "threshold": threshold,
        "passed": result["ratio"] <= threshold,
        "baseline_id": baseline.id,
        "width": result["width"],
        "height": result["height"],
        "current_path": str(current),
    }
