"""068：变更文件 → 影响域 → 受影响用例。"""

from __future__ import annotations

import fnmatch
import logging
from urllib.parse import urlparse

from sqlalchemy import select

from app import db_models
from app.tz import now as tz_now

logger = logging.getLogger(__name__)

UI_KINDS = ("api", "ui")


def _norm_file(path: str) -> str:
    return (path or "").strip().lstrip("./")


def match_code_pattern(changed_file: str, pattern: str) -> bool:
    f = _norm_file(changed_file)
    p = _norm_file(pattern)
    if not f or not p:
        return False
    if p.endswith("/"):
        return f.startswith(p) or f.startswith(p.rstrip("/") + "/")
    return fnmatch.fnmatchcase(f, p)


def normalize_url_path(value: str) -> str | None:
    v = (value or "").strip()
    if not v:
        return None
    if v.startswith("/"):
        return v.split("?", 1)[0]
    try:
        parsed = urlparse(v)
    except ValueError:
        return None
    if not parsed.scheme and not parsed.netloc:
        return v.split("?", 1)[0]
    return parsed.path or "/"


def match_surface(surface: str | None, pattern: str) -> bool:
    if not surface or not pattern:
        return False
    pat = pattern.strip()
    # :id / {id} 视为单段通配
    for token in (":id", "{id}"):
        pat = pat.replace(f"/{token}", "/*")
    if not pat.startswith("/"):
        pat = "/" + pat
    if "*" not in pat and "?" not in pat:
        return surface.rstrip("/") == pat.rstrip("/")
    return fnmatch.fnmatchcase(surface, pat)


def extract_case_surfaces(case) -> set[str]:
    surfaces: set[str] = set()
    kind = getattr(case, "case_kind", "functional")
    if kind == "api":
        spec = getattr(case, "api_spec", None) or {}
        for step in spec.get("steps") or []:
            req = (step or {}).get("request") or {}
            path = normalize_url_path(req.get("url") or "")
            if path:
                surfaces.add(path)
    elif kind == "ui":
        for step in getattr(case, "steps", None) or []:
            structured = getattr(step, "structured_step", None) or {}
            if str(structured.get("action") or "") != "goto":
                continue
            raw = structured.get("value") or structured.get("url") or structured.get("target_name")
            path = normalize_url_path(str(raw or ""))
            if path:
                surfaces.add(path)
    return surfaces


def matched_areas(areas, changed_files: list[str]) -> tuple[list, list[str]]:
    matched = []
    unmatched = []
    for f in changed_files:
        hit = False
        for area in areas:
            if not getattr(area, "enabled", True):
                continue
            patterns = area.code_patterns or []
            if any(match_code_pattern(f, p) for p in patterns):
                if area not in matched:
                    matched.append(area)
                hit = True
        if not hit:
            unmatched.append(f)
    return matched, unmatched


async def select_cases(db, project_id: int, areas: list) -> list:
    cases = (
        await db.execute(
            select(db_models.TestCase).where(
                db_models.TestCase.project_id == project_id,
                db_models.TestCase.case_kind.in_(UI_KINDS),
                db_models.TestCase.status == "active",
                db_models.TestCase.is_template.is_(False),
            )
        )
    ).scalars().all()
    selected = []
    for case in cases:
        surfaces = extract_case_surfaces(case)
        for area in areas:
            if not area.code_patterns:
                continue
            if getattr(area, "broad", False):
                selected.append(case)
                break
            if any(match_surface(s, p) for s in surfaces for p in (area.surface_patterns or [])):
                selected.append(case)
                break
    return selected


async def preview_impact(db, project_id: int, changed_files: list[str]) -> dict:
    areas = (
        await db.execute(
            select(db_models.ImpactArea).where(
                db_models.ImpactArea.project_id == project_id,
                db_models.ImpactArea.enabled.is_(True),
            )
        )
    ).scalars().all()
    matched, unmatched = matched_areas(areas, changed_files)
    cases = await select_cases(db, project_id, matched)
    return {
        "areas": [{"id": a.id, "name": a.name} for a in matched],
        "cases": [
            {"id": c.id, "name": c.name, "case_kind": c.case_kind}
            for c in cases
        ],
        "case_ids": [c.id for c in cases],
        "unmatched": unmatched,
    }


async def trigger_impact(
    db,
    *,
    project_id: int,
    changed_files: list[str],
    environment_id: int | None = None,
    user_id: int | None = None,
    triggered_by: str | None = None,
) -> dict:
    from app.crud import run as crud_run
    from app.services.admission import ensure_batch_admission

    preview = await preview_impact(db, project_id, changed_files)
    case_ids = preview["case_ids"]
    if not case_ids:
        return {**preview, "batch_id": None, "status": "no_cases"}
    await ensure_batch_admission(db, case_ids)
    area_ids = [a["id"] for a in preview["areas"]]
    batch = await crud_run.create_run_batch(
        db, project_id, name="变更选跑", total_cases=len(case_ids),
        triggered_by=triggered_by, source="impact",
        source_id=area_ids[0] if area_ids else None,
    )
    from app.config import get_settings

    payload = {
        "batch_id": batch.id,
        "project_id": project_id,
        "case_ids": case_ids,
        "environment_id": environment_id,
        "user_id": user_id,
        "triggered_by": triggered_by,
    }
    if getattr(get_settings(), "queue_enabled", False):
        from app.services import job_queue

        await job_queue.enqueue(db, "batch", payload)
        status = "queued"
    else:
        import asyncio

        from core.runner._orchestrator import run_batch_test_cases

        async def _run():
            try:
                await run_batch_test_cases(
                    case_ids, project_id, batch_id=batch.id,
                    environment_id=environment_id, triggered_by=triggered_by,
                    owner_id=user_id,
                )
            finally:
                # 093：非队列路径也要做批次收尾（分类汇总/自愈/通知/轮次回填）
                try:
                    from app.services.notifications import notify_batch_completed

                    await notify_batch_completed(batch.id, user_id, max_wait_seconds=1)
                except Exception:  # noqa: BLE001
                    logger.warning("变更选跑批次收尾失败 batch=%s", batch.id, exc_info=True)

        asyncio.create_task(_run())
        status = "running"
    return {**preview, "batch_id": batch.id, "status": status}


async def handle_gitlab_push(db, integration, payload: dict) -> dict:
    """解析 GitLab push，去重后触发影响域执行。"""
    after = str(payload.get("after") or "")
    if after and integration.last_commit_sha == after:
        return {"skipped": True, "reason": "duplicate_commit", "batch_id": None}
    files: list[str] = []
    for commit in payload.get("commits") or []:
        for key in ("added", "modified", "removed"):
            files.extend(commit.get(key) or [])
    if not files:
        return {"skipped": True, "reason": "no_changed_files", "batch_id": None}
    result = await trigger_impact(
        db,
        project_id=int(integration.project_id),
        changed_files=sorted(set(files)),
        environment_id=integration.environment_id,
        user_id=integration.created_by,
        triggered_by="gitlab",
    )
    integration.last_commit_sha = after or integration.last_commit_sha
    integration.last_event_at = tz_now()
    await db.commit()
    return result
