"""097 Harness 固化用例回放：独立 Playwright 执行，不依赖 LLM / Agent。"

回放语义：
- 优先使用环境/项目 base_url，本地录制动作按 path 重新拼接（换环境可回放）；
- 元素用固化时的 role + accessible name 语义定位（ref 仅作辅助，跨会话失效）；
- 每步留证截图，结果写 report.json 并按标准 TestRun/RunLog 落库。
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from datetime import datetime

from app.tz import now as tz_now

logger = logging.getLogger(__name__)


def _resolve_base_url(base_url: str | None, environment_base: str | None, project_base: str | None) -> str:
    return (base_url or environment_base or project_base or "").strip().rstrip("/")


def _goto_url(step: dict, base: str) -> str:
    target = str(step.get("url") or "").strip()
    path = str(step.get("path") or "").strip()
    if path and base:
        if not path.startswith("/"):
            path = "/" + path
        return base + path
    return target


def _semantic_candidates(page, step: dict) -> list:
    info = step.get("target_info") or {}
    role = str(info.get("role") or "").strip()
    name = str(info.get("name") or "").strip()
    target = str(step.get("target") or "").strip()
    locators = []
    if role and name and role not in ("generic", "img", "image"):
        try:
            locators.append(page.get_by_role(role, name=name, exact=True))
            locators.append(page.get_by_role(role, name=name))
        except Exception:  # noqa: BLE001 - 非法 role 回退
            pass
    if name:
        try:
            locators.append(page.get_by_label(name, exact=True))
            locators.append(page.get_by_placeholder(name, exact=True))
            locators.append(page.get_by_role("button", name=name, exact=True))
            locators.append(page.get_by_text(name, exact=True))
            locators.append(page.get_by_text(name))
        except Exception:  # noqa: BLE001
            pass
    if target:
        try:
            if target.startswith(("css=", "text=", "xpath=")):
                locators.append(page.locator(target))
            elif target.startswith(("#", ".", "[", "//", "(")):
                locators.append(page.locator(target))
            elif " " in target and not target.startswith(("textbox", "button", "link")):
                locators.append(page.get_by_text(target))
        except Exception:  # noqa: BLE001
            pass
    try:
        locators.append(page.locator(f'[ref="{target}"]'))
    except Exception:  # noqa: BLE001
        pass
    return locators


async def _find_locator(page, step: dict):
    locators = _semantic_candidates(page, step)
    last_error = None
    for locator in locators:
        try:
            count = await locator.count()
            if count > 0:
                return locator.first
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    info = step.get("target_info") or {}
    label = " ".join(x for x in (info.get("role") or "", info.get("name") or step.get("target") or "") if x).strip()
    raise RuntimeError(f"未找到元素：{label or '未知元素'}" + (f"（{last_error}）" if last_error else ""))


def _assertion_description(assertion: dict) -> str:
    atype = assertion.get("type")
    value = assertion.get("value")
    labels = {"url_contains": "URL 包含", "title_contains": "标题包含", "heading_contains": "页面标题包含", "text_contains": "页面文本包含"}
    return f"断言：{labels.get(atype, atype)} {value}"


async def _check_assertion(page, assertion: dict) -> tuple[bool, str | None]:
    atype = assertion.get("type")
    value = str(assertion.get("value") or "")
    optional = bool(assertion.get("optional"))
    try:
        if atype == "url_contains":
            ok = value.lower() in (page.url or "").lower()
            return ok, None if ok else f"当前 URL {page.url} 不包含 {value}"
        if atype == "title_contains":
            title = await page.title()
            ok = value in title
            return ok, None if ok else f"页面标题「{title}」不包含「{value}」"
        if atype in ("heading_contains", "text_contains"):
            count = await page.get_by_text(value, exact=False).count()
            ok = count > 0
            if not ok and optional:
                return True, None
            return ok, None if ok else f"页面未找到文本「{value}」"
        return True, None
    except Exception as exc:  # noqa: BLE001
        if optional:
            return True, None
        return False, f"断言执行异常：{exc}"


async def replay_case(
    case_id: int,
    tc,
    spec: dict,
    *,
    base_url: str | None = None,
    environment_id: int | None = None,
    batch_id: int | None = None,
    run_id: int | None = None,
) -> dict:
    """执行固化回放；返回兼容 OTA 结果字典。"""
    from app import db_models
    from app.crud import environment as env_crud
    from app.database import AsyncSessionLocal
    from app.services.harness_solidify import _spec_summary
    from core.playwright_manager import PlaywrightMCPManager
    from core.runner._persistence import save_run_results

    start_time = tz_now()
    start_monotonic = time.monotonic()
    project_id = int(getattr(tc, "project_id", 0) or 0)
    case_name = getattr(tc, "name", "") or "固化用例"

    env_base = None
    try:
        async with AsyncSessionLocal() as db:
            project = await db.get(db_models.Project, project_id) if project_id else None
            project_base = getattr(project, "base_url", None) if project else None
            if environment_id:
                env = await env_crud.get_environment(db, environment_id)
                if env is not None and int(getattr(env, "project_id", 0) or 0) == project_id:
                    env_base = getattr(env, "base_url", None)
    except Exception:  # noqa: BLE001
        logger.warning("回放解析 base_url 失败 case_id=%s", case_id, exc_info=True)
        project_base = None
    base = _resolve_base_url(base_url, env_base, project_base)

    artifacts = os.path.join("reports", f"harness_replay_{batch_id or 'single'}_{case_id}_{uuid.uuid4().hex[:8]}")
    screenshots_dir = os.path.join(artifacts, "screenshots")
    os.makedirs(screenshots_dir, exist_ok=True)

    steps = list(spec.get("steps") or [])
    report_steps: list[dict] = []
    logs: list[dict] = []
    error_message: str | None = None
    final_status = "passed"
    browser = None
    pw = None

    def _shot_rel(idx: int, suffix: str = "") -> str:
        return os.path.join(artifacts, "screenshots", f"step-{idx:02d}{suffix}.png")

    async def _screenshot(page, rel_path: str) -> str | None:
        try:
            await page.screenshot(path=rel_path, full_page=False)
            return rel_path.replace("\\", "/")
        except Exception:  # noqa: BLE001
            logger.warning("回放截图失败 path=%s", rel_path, exc_info=True)
            return None

    try:
        from playwright.async_api import async_playwright

        chrome_exe = None
        try:
            chrome_exe = PlaywrightMCPManager._resolve_chrome_exe(None)
        except Exception:  # noqa: BLE001
            chrome_exe = None
        pw = await async_playwright().start()
        launch_kwargs: dict = {
            "headless": True,
            "args": ["--no-sandbox", "--disable-dev-shm-usage"],
        }
        if chrome_exe:
            launch_kwargs["executable_path"] = chrome_exe
        browser = await pw.chromium.launch(**launch_kwargs)
        context = await browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
        page = await context.new_page()
        page.set_default_timeout(8000)

        for idx, step in enumerate(steps, start=1):
            action = step.get("action")
            info = step.get("target_info") or {}
            label = " ".join(x for x in (info.get("role") or "", info.get("name") or "") if x).strip()
            if action == "goto":
                description = f"打开 {_goto_url(step, base) or step.get('url') or ''}"
            elif action == "fill":
                description = f"在「{label or step.get('target')}」输入 {step.get('value') or ''}"
            elif action == "click":
                description = f"点击「{label or step.get('target')}」"
            elif action == "press":
                description = f"按下按键 {step.get('key')}"
            elif action == "wait":
                description = f"等待 {step.get('ms')} 毫秒"
            else:
                description = str(action)
            step_start = time.monotonic()
            try:
                if action == "goto":
                    url = _goto_url(step, base)
                    if not url:
                        raise RuntimeError("goto 缺少 URL")
                    await page.goto(url, wait_until="domcontentloaded", timeout=20000)
                    await page.wait_for_timeout(300)
                elif action == "fill":
                    locator = await _find_locator(page, step)
                    await locator.fill(str(step.get("value") or ""), timeout=8000)
                    await page.wait_for_timeout(120)
                elif action == "click":
                    locator = await _find_locator(page, step)
                    await locator.click(timeout=8000)
                    await page.wait_for_timeout(350)
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=5000)
                    except Exception:  # noqa: BLE001
                        pass
                elif action == "press":
                    await page.keyboard.press(str(step.get("key") or "Enter"))
                    await page.wait_for_timeout(200)
                elif action == "wait":
                    await page.wait_for_timeout(max(0, min(int(step.get("ms") or 0), 30000)))
                else:
                    raise RuntimeError(f"不支持的动作 {action}")
                shot = await _screenshot(page, _shot_rel(idx))
                duration = round(time.monotonic() - step_start, 3)
                report_steps.append({
                    "step_order": idx,
                    "step_number": idx,
                    "description": f"{idx}. {description}",
                    "step_description": description,
                    "success": True,
                    "status": "passed",
                    "screenshot_path": shot,
                    "duration": duration,
                    "error": None,
                })
                logs.append({
                    "step_id": None,
                    "step_order": idx,
                    "level": "INFO",
                    "message": f"{idx}. {description}",
                    "screenshot_path": shot,
                })
            except Exception as exc:  # noqa: BLE001
                duration = round(time.monotonic() - step_start, 3)
                error_message = f"第 {idx} 步失败：{exc}"
                shot = await _screenshot(page, _shot_rel(idx, "-error"))
                report_steps.append({
                    "step_order": idx,
                    "step_number": idx,
                    "description": f"{idx}. {description}",
                    "step_description": description,
                    "success": False,
                    "status": "failed",
                    "screenshot_path": shot,
                    "duration": duration,
                    "error": str(exc),
                })
                logs.append({
                    "step_id": None,
                    "step_order": idx,
                    "level": "ERROR",
                    "message": f"{idx}. {description} 失败: {exc}",
                    "screenshot_path": shot,
                })
                final_status = "failed"
                break

        if final_status == "passed":
            for assertion in spec.get("assertions") or []:
                ok, err = await _check_assertion(page, assertion)
                description = _assertion_description(assertion)
                idx = len(report_steps) + 1
                if not ok:
                    error_message = f"{description} 失败：{err}"
                    final_status = "failed"
                report_steps.append({
                    "step_order": idx,
                    "step_number": idx,
                    "description": f"{idx}. {description}",
                    "step_description": description,
                    "success": ok,
                    "status": "passed" if ok else "failed",
                    "screenshot_path": None,
                    "duration": 0.0,
                    "error": None if ok else err,
                })
                logs.append({
                    "step_id": None,
                    "step_order": idx,
                    "level": "INFO" if ok else "ERROR",
                    "message": description + ("" if ok else f" 失败: {err}"),
                    "screenshot_path": None,
                })
                if not ok:
                    break
    except Exception as exc:  # noqa: BLE001
        logger.exception("固化回放异常 case_id=%s", case_id)
        final_status = "failed"
        error_message = error_message or f"回放执行异常：{exc}"
        logs.append({
            "step_id": None,
            "step_order": None,
            "level": "CRITICAL",
            "message": error_message,
            "screenshot_path": None,
        })
    finally:
        try:
            if browser is not None:
                await browser.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if pw is not None:
                await pw.stop()
        except Exception:  # noqa: BLE001
            pass

    end_time = tz_now()
    duration_total = round(time.monotonic() - start_monotonic, 3)
    if final_status == "passed":
        summary = f"固化回放通过：{_spec_summary(spec)}（{duration_total}s，不调用 LLM）"
    else:
        summary = f"固化回放失败：{error_message or '未知错误'}"
        if not report_steps:
            report_steps.append({
                "step_order": 1,
                "step_number": 1,
                "description": "回放启动",
                "step_description": "回放启动",
                "success": False,
                "status": "failed",
                "screenshot_path": None,
                "duration": duration_total,
                "error": error_message,
            })

    report_path = os.path.join(artifacts, "report.json")
    try:
        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "case_id": case_id,
                    "batch_id": batch_id,
                    "run_id": run_id,
                    "mode": "harness_replay",
                    "status": final_status,
                    "summary": summary,
                    "steps": report_steps,
                },
                fh,
                ensure_ascii=False,
                indent=2,
            )
    except Exception:  # noqa: BLE001
        logger.warning("回头写 replay report.json 失败 case_id=%s", case_id, exc_info=True)
        report_path = None

    saved_run_id = run_id
    try:
        saved_run_id = await save_run_results(
            case_id,
            final_status,
            start_time,
            end_time,
            duration_total,
            report_path,
            None,
            logs,
            batch_id=batch_id,
            run_id=run_id,
        )
    except Exception:  # noqa: BLE001
        logger.exception("回放写入 TestRun 失败 case_id=%s", case_id)

    return {
        "case_id": case_id,
        "status": final_status,
        "agent_run_id": None,
        "run_id": saved_run_id,
        "batch_id": batch_id,
        "turns_used": 0,
        "result": summary,
        "error": error_message,
        "mode": "harness_replay",
    }
