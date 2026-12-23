"""097 会话固化：把 Harness 会话的浏览器操作事件转成可独立回放的 UI 用例。"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from urllib.parse import urlparse

from fastapi import HTTPException
from sqlalchemy import select

from app.tz import now as tz_now

logger = logging.getLogger(__name__)

SOLIDIFY_VERSION = 1

_SNAPSHOT_LINE_RE = re.compile(
    r'^\s*-\s+(?P<role>[A-Za-z][A-Za-z0-9_-]*)(?:\s+"(?P<name>[^"]*)")?(?:.*?\[ref=(?P<ref>[A-Za-z0-9_-]+)\])?'
)
_PAGE_URL_RE = re.compile(r'Page URL:\s*(\S+)')
_PAGE_TITLE_RE = re.compile(r'Page Title:\s*(.+)')
_HEADING_RE = re.compile(r'^\s*-\s+heading\s+"([^"]+)"', re.MULTILINE)


def _is_local_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return False
    return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1")


def _url_path(url: str) -> str:
    try:
        parsed = urlparse(url)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        return path
    except Exception:  # noqa: BLE001
        return "/"


def _parse_snapshot(text: str) -> dict:
    refs: dict[str, dict] = {}
    for line in (text or "").splitlines():
        match = _SNAPSHOT_LINE_RE.match(line)
        if not match:
            continue
        ref = match.group("ref")
        if not ref:
            continue
        refs[ref] = {
            "role": match.group("role") or "",
            "name": match.group("name") or "",
            "ref": ref,
        }
    url_match = _PAGE_URL_RE.search(text or "")
    title_match = _PAGE_TITLE_RE.search(text or "")
    headings = _HEADING_RE.findall(text or "")
    return {
        "refs": refs,
        "url": url_match.group(1).strip() if url_match else "",
        "title": title_match.group(1).strip() if title_match else "",
        "headings": headings,
    }


def _snapshot_of(data) -> str:
    if isinstance(data, dict):
        value = data.get("snapshot")
        if isinstance(value, str):
            return value
    return ""


def _tool_pairs(events: list) -> list[tuple[dict, dict]]:
    pairs: list[tuple[dict, dict]] = []
    pending_call: dict | None = None
    for event in events:
        etype = event.type if hasattr(event, "type") else event.get("type")
        payload = event.payload if hasattr(event, "payload") else event.get("payload")
        payload = payload or {}
        if etype == "tool_call":
            pending_call = payload
        elif etype == "tool_result" and pending_call is not None:
            if payload.get("name") == pending_call.get("name"):
                pairs.append((pending_call, payload))
                pending_call = None
            elif payload.get("ok") is False:
                pending_call = None
    return pairs


def build_replay_spec(session_row, events: list) -> dict:
    """从会话事件构建 replay spec（纯函数，便于单测）。"""
    steps: list[dict] = []
    refs: dict[str, dict] = {}
    current_url = ""
    current_title = ""
    headings: list[str] = []
    pending_call: dict | None = None

    def add_action(step: dict) -> None:
        step["index"] = len(steps) + 1
        steps.append(step)

    for event in events:
        etype = event.type if hasattr(event, "type") else event.get("type")
        payload = event.payload if hasattr(event, "payload") else event.get("payload")
        payload = payload or {}
        if etype == "tool_call":
            pending_call = payload
            continue
        if etype != "tool_result" or pending_call is None:
            continue
        call = pending_call
        pending_call = None
        name = call.get("name") or ""
        args = call.get("arguments") or {}
        if not payload.get("ok"):
            # 失败的动作不进入回放（可能只是探索性失败）
            continue
        data = payload.get("data")
        snap_text = _snapshot_of(data)
        # 097：每次成功工具结果里的 snapshot 都可用于刷新 refs/URL/标题；
        # 不强制 Agent 额外调用 browser_snapshot。browser_goto 后旧 refs 失效，用新快照替换。
        if payload.get("ok"):
            parsed = _parse_snapshot(snap_text)
            if parsed["url"]:
                current_url = parsed["url"]
            if parsed["title"]:
                current_title = parsed["title"]
            if parsed["headings"]:
                headings = parsed["headings"]
            if name == "browser_goto":
                refs = parsed["refs"]
            elif parsed["refs"]:
                # 非跳转动作：快照可能是局部增量，合并而不是整体替换，避免丢掉仍在页面上的 ref
                refs = {**refs, **parsed["refs"]}
        if name == "browser_snapshot":
            parsed = _parse_snapshot(snap_text)
            refs = parsed["refs"]
            if parsed["url"]:
                current_url = parsed["url"]
            if parsed["title"]:
                current_title = parsed["title"]
            if parsed["headings"]:
                headings = parsed["headings"]
            continue
        if name == "browser_goto":
            url = str(args.get("url") or "").strip()
            if not url:
                continue
            if not current_url and url.startswith("http"):
                current_url = url
            step = {"action": "goto", "url": url}
            if _is_local_url(url):
                step["path"] = _url_path(url)
                step["local"] = True
            add_action(step)
            continue
        if name == "browser_fill":
            target = str(args.get("target") or "").strip()
            value = args.get("value")
            if not target:
                continue
            info = refs.get(target) or {}
            add_action(
                {
                    "action": "fill",
                    "target": target,
                    "value": "" if value is None else str(value),
                    "target_info": {
                        "role": info.get("role") or "",
                        "name": info.get("name") or "",
                    },
                }
            )
            continue
        if name == "browser_click":
            target = str(args.get("target") or "").strip()
            if not target:
                continue
            info = refs.get(target) or {}
            add_action(
                {
                    "action": "click",
                    "target": target,
                    "target_info": {
                        "role": info.get("role") or "",
                        "name": info.get("name") or "",
                    },
                }
            )
            continue
        if name == "browser_press":
            key = str(args.get("key") or "").strip()
            if key:
                add_action({"action": "press", "key": key})
            continue
        if name == "browser_wait":
            try:
                ms = int(args.get("ms") or 0)
            except (TypeError, ValueError):
                ms = 0
            if ms > 0:
                add_action({"action": "wait", "ms": min(ms, 30000)})
            continue
        # browser_screenshot 等只留证，不进入回放步骤

    assertions: list[dict] = []
    final_url = current_url
    if final_url:
        target = _url_path(final_url) if _is_local_url(final_url) else final_url
        if target and target != "/":
            assertions.append({"type": "url_contains", "value": target})
    if current_title:
        assertions.append({"type": "title_contains", "value": current_title})
    if headings:
        assertions.append({"type": "heading_contains", "value": headings[0][:120], "optional": True})

    title = (getattr(session_row, "title", "") or "").strip()
    goal = (getattr(session_row, "goal", "") or "").strip()
    spec = {
        "version": SOLIDIFY_VERSION,
        "goal": goal,
        "title": title,
        "source_session_id": getattr(session_row, "id", ""),
        "target_url": final_url,
        "steps": steps,
        "assertions": assertions,
    }
    return spec


def _spec_summary(spec: dict) -> str:
    steps = spec.get("steps") or []
    return f"{len(steps)} 步操作，{len(spec.get('assertions') or [])} 项断言"


def _validate_spec(spec: dict) -> None:
    if not isinstance(spec, dict) or not isinstance(spec.get("steps"), list):
        raise ValueError("回放 spec 非法")
    if not spec["steps"]:
        raise ValueError("没有可回放的浏览器操作")
    allowed = {"goto", "click", "fill", "press", "wait"}
    for idx, step in enumerate(spec["steps"]):
        if not isinstance(step, dict) or step.get("action") not in allowed:
            raise ValueError(f"第 {idx + 1} 步动作不受支持")
    for assertion in spec.get("assertions") or []:
        if not isinstance(assertion, dict) or not assertion.get("type"):
            raise ValueError("断言格式非法")


async def create_case_from_session(db, user, session_id: str, *, name: str | None = None, description: str | None = None) -> dict:
    """把一次已完成/失败的会话固化为 UI 用例；已固化则更新同一用例。"""
    from app.db_models import AgentEvent as HarnessEvent
    from app.db_models import TestCase, TestStep
    from app.crud.testcase import get_next_project_case_number
    from app.services import agent_harness as harness_svc

    session = await harness_svc.get_session_row(db, session_id, user)
    events = (
        await db.execute(select(HarnessEvent).where(HarnessEvent.session_id == session_id).order_by(HarnessEvent.seq.asc()))
    ).scalars().all()
    spec = build_replay_spec(session, events)
    try:
        _validate_spec(spec)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if session.id == "":
        raise HTTPException(status_code=400, detail="会话标识为空")

    project = None
    if session.project_id is not None:
        from app.db_models import Project

        project = await db.get(Project, session.project_id)
    case_name = (name or session.title or "Harness 固化用例").strip()[:255]
    case_description = (description or "").strip() or (
        f"由 Harness 会话 {session.id} 固化。\n目标：{session.goal or session.title or ''}\n"
        f"回放：{_spec_summary(spec)}（环境 base_url 优先，路径自动拼接）"
    )[:4000]

    existing = None
    if session.solidified_case_id:
        existing = await db.get(TestCase, session.solidified_case_id)
    if existing is not None:
        case = existing
        case.name = case_name
        case.description = case_description
        for step in list(case.steps or []):
            await db.delete(step)
        await db.flush()
    else:
        next_no = await get_next_project_case_number(db, session.project_id) if session.project_id is not None else 0
        case = TestCase(
            project_id=session.project_id or 0,
            project_case_number=next_no,
            name=case_name,
            description=case_description,
            case_kind="ui",
            status="active",
            priority="medium",
            tags="harness,固化",
        )
        db.add(case)
        await db.flush()

    for idx, step in enumerate(spec["steps"], start=1):
        action = step.get("action")
        info = step.get("target_info") or {}
        role = info.get("role") or ""
        label = info.get("name") or ""
        if action == "goto":
            desc = f"打开 {step.get('path') or step.get('url') or ''}"
        elif action == "fill":
            desc = f"在「{label or step.get('target')}」输入 {step.get('value') or ''}"
            if role:
                desc += f"（{role}）"
        elif action == "click":
            desc = f"点击「{label or step.get('target')}」"
            if role:
                desc += f"（{role}）"
        elif action == "press":
            desc = f"按下按键 {step.get('key')}"
        elif action == "wait":
            desc = f"等待 {step.get('ms')} 毫秒"
        else:
            desc = str(action)
        step_assertions = []
        if idx == len(spec["steps"]):
            step_assertions = [a for a in (spec.get("assertions") or []) if not a.get("optional")]
        db.add(
            TestStep(
                case_id=case.id,
                step_order=idx,
                description=desc[:500],
                parsed_result="",
                assertions=step_assertions,
                structured_step=step,
                cacheable=False,
            )
        )

    spec_json = json.dumps(spec, ensure_ascii=False)
    case.compiled_script = spec_json
    case.compiled_script_hash = hashlib.sha256(spec_json.encode("utf-8")).hexdigest()
    case.compiled_at = tz_now()
    case.compiled_script_meta = {"harness_replay": spec, "solidified_from_session": session.id}
    session.solidified_case_id = case.id
    await db.commit()
    await db.refresh(case)
    return {
        "case_id": case.id,
        "case_name": case.name,
        "project_id": case.project_id,
        "step_count": len(spec["steps"]),
        "assertion_count": len(spec.get("assertions") or []),
        "steps": [s["action"] for s in spec["steps"]],
        "spec": spec,
        "updated": existing is not None,
    }


def validate_solidified_case(case) -> dict | None:
    """读取用例上的 harness 回放 spec；非回放用例返回 None。"""
    meta = getattr(case, "compiled_script_meta", None) or {}
    spec = meta.get("harness_replay") if isinstance(meta, dict) else None
    if not isinstance(spec, dict):
        # 兜底：compiled_script 本身即 replay spec（固化时同时写入）
        raw = getattr(case, "compiled_script", None) or ""
        if isinstance(raw, str) and raw.strip().startswith("{"):
            try:
                candidate = json.loads(raw)
            except Exception:  # noqa: BLE001
                candidate = None
            if isinstance(candidate, dict) and isinstance(candidate.get("steps"), list):
                spec = candidate
    if not isinstance(spec, dict) or not isinstance(spec.get("steps"), list):
        return None
    if not spec["steps"]:
        return None
    return spec
