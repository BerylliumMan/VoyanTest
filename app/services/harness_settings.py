"""098 Harness 设置域服务：设置总览、系统体检、AI 配置、Profile 与 Worker 状态。

约束：
- 写操作（更新 AI 配置 / Profile）仅 admin；API key 只写不读，所有输出与变更记录打码。
- `check_settings` 先做确定性规则检查，`use_llm=True` 时再请模型给出解读；模型不可用回落规则。
- 本模块不直接暴露明文密钥；调用方只能看到 `api_key_set` 与 `***`。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

from fastapi import HTTPException
from sqlalchemy import func, select

from app.services.access import require_project_admin
from app.services.harness_changes import list_changes, record_change
from app.tz import now as tz_now

logger = logging.getLogger(__name__)

MASK = "***"
_AI_ALLOWED = {"model", "api_base", "temperature", "max_context_tokens", "enable_thinking", "api_key"}
_PROFILE_ALLOWED = {
    "display_name", "description", "system_prompt", "tool_allowlist", "approval_tools",
    "max_turns", "max_tool_calls", "timeout_s",
}
_PROFILE_READONLY = {"name", "is_builtin", "id"}
SETTINGS_SYSTEM = (
    "你是 VoyanTest 平台运维助手。根据系统体检结果给出简洁、可执行的中文解读："
    "优先说明阻塞问题和修复步骤，不要编造结果中没有的信息。"
    '只输出 JSON：{"summary": "一句话结论", "suggestions": ["建议1", "建议2"]}。'
)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    try:
        return dt.isoformat()
    except Exception:  # noqa: BLE001
        return str(dt)


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise HTTPException(status_code=422, detail=f"{name} 必须是整数")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"{name} 必须是整数") from None


def _as_float(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise HTTPException(status_code=422, detail=f"{name} 必须是数字")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"{name} 必须是数字") from None


def _as_str(value: Any, name: str, *, allow_empty: bool = True, max_len: int = 2000) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise HTTPException(status_code=422, detail=f"{name} 必须是字符串")
    value = value.strip()
    if not allow_empty and not value:
        raise HTTPException(status_code=422, detail=f"{name} 不能为空")
    if len(value) > max_len:
        raise HTTPException(status_code=422, detail=f"{name} 过长（上限 {max_len} 字符）")
    return value


# ── AI 配置 ────────────────────────────────────────────────────────────────


async def _get_ai_row(db):
    from app.db_models import AIConfig

    return await db.get(AIConfig, 1)


def _ai_payload(row) -> dict:
    if row is None:
        return {
            "configured": False,
            "model": None,
            "api_base": None,
            "temperature": None,
            "max_context_tokens": None,
            "enable_thinking": None,
            "api_key_set": False,
        }
    model = str(getattr(row, "model", "") or "")
    api_base = str(getattr(row, "api_base", "") or "")
    return {
        "configured": bool(model and api_base and getattr(row, "api_key", "")),
        "model": model or None,
        "api_base": api_base or None,
        "temperature": getattr(row, "temperature", None),
        "max_context_tokens": getattr(row, "max_context_tokens", None),
        "enable_thinking": bool(getattr(row, "enable_thinking", False)),
        "api_key_set": bool(getattr(row, "api_key", "")),
    }


def _masked_ai(row) -> dict:
    """变更记录/预览用快照：密钥永远打码，不输出明文。"""
    data = _ai_payload(row)
    data["api_key"] = MASK if data.pop("api_key_set") else ""
    return data


def _ai_fields_complete(row) -> tuple[bool, list[str]]:
    missing = []
    if row is None:
        return False, ["model", "api_base", "api_key"]
    if not str(getattr(row, "model", "") or "").strip():
        missing.append("model")
    if not str(getattr(row, "api_base", "") or "").strip():
        missing.append("api_base")
    if not str(getattr(row, "api_key", "") or "").strip():
        missing.append("api_key")
    return not missing, missing


async def _resolve_admin(db, user):
    await require_project_admin(user)
    return user


def _sanitize_error(exc: Exception) -> str:
    msg = str(exc) or exc.__class__.__name__
    if "<!DOCTYPE" in msg or "<html" in msg.lower() or msg.count(">") > 5:
        return "API 返回了非 JSON 响应（请检查 API Base URL 与 API Key）"
    return msg[:300]


async def probe_model_connection(
    *,
    model: str,
    api_key: str,
    api_base: str,
    prompt: str | None = None,
    timeout_s: float = 30.0,
) -> dict:
    """向 OpenAI 兼容接口发最小请求验证连通性；只返回耗时/预览/错误，绝不回显密钥。"""
    started = time.monotonic()
    if not model or not api_key or not api_base:
        return {"ok": False, "latency_ms": 0, "reply_preview": "", "error": "模型配置不完整", "model": model or None}
    text = (prompt or "").strip() or "Respond with only the word: OK"
    text = text[:500]
    try:
        import openai
        from openai import AsyncOpenAI
        from core.llm_wrapper import zen_extra_headers

        client = AsyncOpenAI(
            api_key=api_key,
            base_url=api_base,
            default_headers=zen_extra_headers(api_base),
        )
        resp = await asyncio.wait_for(
            client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": text}],
                max_tokens=24,
            ),
            timeout=timeout_s,
        )
        raw = ""
        try:
            raw = resp.choices[0].message.content or ""
        except Exception:  # noqa: BLE001
            raw = ""
        reply = " ".join(str(raw).split())[:200]
        return {
            "ok": True,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "reply_preview": reply,
            "error": None,
            "model": model,
        }
    except (openai.OpenAIError, asyncio.TimeoutError, OSError) as exc:  # type: ignore[name-defined]
        logger.info("模型连通性测试失败: %s", _sanitize_error(exc))
        return {
            "ok": False,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "reply_preview": "",
            "error": _sanitize_error(exc),
            "model": model,
        }
    except Exception as exc:  # noqa: BLE001
        logger.info("模型连通性测试异常: %s", _sanitize_error(exc))
        return {
            "ok": False,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "reply_preview": "",
            "error": _sanitize_error(exc),
            "model": model,
        }


def _resolve_model_test_values(row, patch: dict | None) -> dict:
    patch = patch or {}
    model = str(patch.get("model") or getattr(row, "model", "") or "").strip()
    api_base = str(patch.get("api_base") or getattr(row, "api_base", "") or "").strip()
    raw_key = patch.get("api_key")
    if raw_key is None or raw_key == MASK or raw_key == "":
        api_key = str(getattr(row, "api_key", "") or "")
    else:
        api_key = str(raw_key).strip()
    return {"model": model, "api_key": api_key, "api_base": api_base}


async def test_model(
    db,
    user,
    *,
    patch: dict | None = None,
    prompt: str | None = None,
    timeout_s: float = 30.0,
) -> dict:
    """测试当前或临时覆盖的模型配置；不保存配置、不返回密钥。"""
    await _resolve_admin(db, user)
    patch = patch or {}
    allowed = {"model", "api_base", "api_key", "prompt"}
    unknown = sorted(set(patch) - allowed)
    if unknown and any(k not in {"prompt"} for k in unknown):
        raise HTTPException(status_code=422, detail=f"不支持的字段: {', '.join(unknown)}")
    row = await _get_ai_row(db)
    values = _resolve_model_test_values(row, patch)
    effective_prompt = (prompt if prompt is not None else patch.get("prompt"))
    result = await probe_model_connection(
        model=values["model"], api_key=values["api_key"], api_base=values["api_base"],
        prompt=str(effective_prompt) if effective_prompt else None,
        timeout_s=timeout_s,
    )
    result["temporary"] = bool(patch)
    return result


# ── Profile / 工具目录 ─────────────────────────────────────────────────────


def _tool_catalog(profiles: list[Any]) -> list[dict]:
    from core.agent_harness.tool_risks import risk_of
    from core.agent_harness.tools import TOOL_DEFINITIONS

    approved: set[str] = set()
    for p in profiles:
        approval = p.get("approval_tools") if isinstance(p, dict) else getattr(p, "approval_tools", None)
        for name in approval or []:
            approved.add(str(name))
    out = []
    seen: set[str] = set()
    for definition in TOOL_DEFINITIONS:
        name = str((definition.get("function") or {}).get("name") or "")
        if not name or name in seen:
            continue
        seen.add(name)
        risk = risk_of(name)
        out.append({
            "name": name,
            "risk": risk,
            "approval_required": risk != "read" or name in approved,
        })
    return out


def _profile_admin_dict(row) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "display_name": row.display_name,
        "description": row.description or "",
        "is_builtin": bool(row.is_builtin),
        "tool_allowlist": list(row.tool_allowlist or []),
        "approval_tools": list(row.approval_tools or []),
        "max_turns": row.max_turns,
        "max_tool_calls": row.max_tool_calls,
        "timeout_s": row.timeout_s,
        "updated_at": _iso(row.updated_at),
    }


def _profile_change_snapshot(row) -> dict:
    return {
        "display_name": row.display_name or "",
        "description": row.description or "",
        "system_prompt": row.system_prompt or "",
        "tool_allowlist": list(row.tool_allowlist or []),
        "approval_tools": list(row.approval_tools or []),
        "max_turns": row.max_turns,
        "max_tool_calls": row.max_tool_calls,
        "timeout_s": row.timeout_s,
    }


def _validate_tool_list(value: Any, field: str) -> list[str]:
    if not isinstance(value, list):
        raise HTTPException(status_code=422, detail=f"{field} 必须是字符串数组")
    from core.agent_harness.tools import TOOL_NAMES

    known = set(TOOL_NAMES)
    out: list[str] = []
    unknown: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise HTTPException(status_code=422, detail=f"{field} 只能包含非空字符串")
        name = item.strip()
        if name not in known:
            unknown.append(name)
        if name not in out:
            out.append(name)
    if unknown:
        raise HTTPException(status_code=422, detail=f"{field} 含未知工具: {', '.join(sorted(unknown))}")
    return out


async def list_profiles_admin(db, user, *, project_id: int | None = None) -> dict:
    """返回可编辑 Profile 列表（管理员），含 updated_at 与完整可编辑字段。"""
    await _resolve_admin(db, user)
    from app.db_models import AgentProfile
    from app.services.agent_harness import seed_builtin_profiles

    await seed_builtin_profiles(db)
    rows = (await db.execute(select(AgentProfile).order_by(AgentProfile.id))).scalars().all()
    items = []
    for row in rows:
        data = _profile_admin_dict(row)
        data["system_prompt"] = row.system_prompt or ""
        items.append(data)
    return {"items": items}


# ── 体检 ─────────────────────────────────────────────────────────────────


def _worker_lease_sec() -> int:
    from app.config import get_settings

    return max(5, int(getattr(get_settings(), "worker_lease_sec", 40) or 40))


async def _worker_items(db) -> list[dict]:
    from app.db_models import WorkerHeartbeat

    rows = (await db.execute(select(WorkerHeartbeat).order_by(WorkerHeartbeat.heartbeat_at.desc()))).scalars().all()
    now = tz_now()
    lease = timedelta(seconds=_worker_lease_sec())
    items = []
    for row in rows:
        hb = row.heartbeat_at
        if hb is not None and hb.tzinfo is None:
            hb = hb.replace(tzinfo=now.tzinfo)
        alive = str(row.status or "") != "dead" and hb is not None and hb >= now - lease
        items.append({
            "worker_id": row.worker_id,
            "hostname": row.hostname,
            "pid": row.pid,
            "status": row.status or "live",
            "alive": bool(alive),
            "version": None,
            "started_at": _iso(row.started_at),
            "heartbeat_at": _iso(row.heartbeat_at),
        })
    return items


async def _workers_summary(db) -> dict:
    items = await _worker_items(db)
    return {
        "online": sum(1 for item in items if item["alive"]),
        "total": len(items),
        "items": items,
    }


async def _queue_summary(db) -> dict:
    from app.db_models import QueuedJob

    counts: dict[str, int] = {}
    try:
        rows = (await db.execute(select(QueuedJob.status, func.count()).group_by(QueuedJob.status))).all()
        counts = {str(status or "unknown"): int(count or 0) for status, count in rows}
    except Exception:  # noqa: BLE001 - 队列表缺失时返回空统计
        logger.debug("queue 统计失败", exc_info=True)
    return {
        "queued": counts.get("queued", 0),
        "running": counts.get("running", 0),
        "completed": counts.get("completed", 0),
        "failed": counts.get("failed", 0),
        "total": sum(counts.values()),
    }


async def _agents_summary(db) -> dict:
    from app.db_models import Agent

    try:
        rows = (await db.execute(select(Agent).order_by(Agent.id))).scalars().all()
    except Exception:  # noqa: BLE001
        return {"total": 0, "online": 0, "items": []}
    items = [
        {
            "id": row.id,
            "name": row.name,
            "status": row.status or "offline",
            "last_heartbeat": _iso(row.last_heartbeat),
        }
        for row in rows
    ]
    online = sum(1 for item in items if item["status"] not in ("offline", "disconnected", "dead", "error"))
    return {"total": len(items), "online": online, "items": items}


def _mcp_check() -> dict:
    from core.playwright_manager import build_mcp_launch, resolve_mcp_cli

    cli = resolve_mcp_cli()
    command, args = build_mcp_launch(cli, [])
    import shutil

    found = bool(cli and shutil.which(command or ""))
    if found:
        return {"ok": True, "detail": f"本地 @playwright/mcp：{cli}"}
    if not cli:
        if shutil.which(command or ""):
            return {"ok": True, "detail": "@playwright/mcp 本地 CLI 未找到，将回退 npx（需要网络）"}
        return {"ok": False, "detail": "未找到 @playwright/mcp CLI，且 npx/node 不可用"}
    return {"ok": False, "detail": f"@playwright/mcp CLI 存在但解释器 {command} 不可用"}


async def check_settings(
    db,
    user,
    *,
    project_id: int | None = None,
    use_llm: bool = False,
    tester: Callable[[], Any] | None = None,
) -> dict:
    """系统体检：确定性规则项优先；可选模型解读，失败回落规则。"""
    await _resolve_admin(db, user)
    if project_id is not None:
        # 设置是全局的；仅校验传入项目存在/可访问
        from app.services.access import ensure_project_access

        ensure_project_access(user, int(project_id))

    from app.db_models import AgentProfile
    from app.services.agent_harness import seed_builtin_profiles

    row = await _get_ai_row(db)
    await seed_builtin_profiles(db)
    profiles = (await db.execute(select(AgentProfile).order_by(AgentProfile.id))).scalars().all()
    profiles_data = [_profile_admin_dict(p) for p in profiles]
    tools = _tool_catalog(profiles_data)
    workers = await _workers_summary(db)

    checks: list[dict] = []

    def add(cid: str, label: str, ok: bool, detail: str) -> None:
        checks.append({"id": cid, "label": label, "ok": bool(ok), "detail": detail})

    # 1) AI 配置完整
    complete, missing = _ai_fields_complete(row)
    add(
        "ai_config_complete",
        "AI 模型配置完整",
        complete,
        "已配置模型、API Base 与 API Key" if complete else f"缺少: {', '.join(missing)}",
    )

    # 2) 模型连通性（可注入 tester 便于测试）
    if not complete:
        add("ai_connection", "模型接口连通", False, "模型配置不完整，跳过连通性测试")
    else:
        probe: dict | None = None
        try:
            if tester is not None:
                res = tester()
                if inspect.isawaitable(res):
                    res = await res
                if isinstance(res, dict):
                    probe = res
                else:
                    probe = {"ok": bool(res), "detail": "" if res else "测试未通过"}
            else:
                raw = await probe_model_connection(
                    model=str(row.model or ""), api_key=str(row.api_key or ""), api_base=str(row.api_base or "")
                )
                probe = {
                    "ok": bool(raw.get("ok")),
                    "detail": (
                        f"连接成功（{raw.get('latency_ms', 0)}ms）"
                        if raw.get("ok")
                        else f"连接失败：{raw.get('error') or '未知错误'}"
                    ),
                }
        except Exception as exc:  # noqa: BLE001
            probe = {"ok": False, "detail": f"连接失败：{_sanitize_error(exc)}"}
        add("ai_connection", "模型接口连通", bool(probe.get("ok")), str(probe.get("detail") or ""))

    # 3) Profile 工具白名单合法
    from core.agent_harness.tools import TOOL_NAMES

    known = set(TOOL_NAMES)
    unknown_tools = sorted(
        {name for p in profiles_data for name in (p.get("tool_allowlist") or []) if name not in known}
    )
    empty_profiles = [p.get("name") or str(p.get("id")) for p in profiles_data if not (p.get("tool_allowlist") or [])]
    profiles_ok = bool(profiles_data) and not unknown_tools
    detail = f"{len(profiles_data)} 个 Profile"
    if unknown_tools:
        detail += f"；未知工具: {', '.join(unknown_tools)}"
    if empty_profiles:
        detail += f"；未配置白名单: {', '.join(empty_profiles)}"
    add("profiles_tools_valid", "Profile 与工具白名单有效", profiles_ok, detail)

    # 4) 写工具审批策略覆盖
    from core.agent_harness.tool_risks import WRITE_TOOLS

    covered = {name for p in profiles_data for name in (p.get("tool_allowlist") or [])}
    missing_write = sorted(set(WRITE_TOOLS) - covered)
    # 所有非 read 工具必须在工具目录里带 approval_required（防 TOOL_RISKS 漏登记）
    risk_gaps = sorted(
        t["name"] for t in tools if t["risk"] != "read" and not t.get("approval_required")
    )
    approval_ok = not missing_write and not risk_gaps
    detail = f"{len(WRITE_TOOLS)} 个写/破坏性工具"
    if missing_write:
        detail += f"；未被任何 Profile 允许: {', '.join(missing_write)}"
    if risk_gaps:
        detail += f"；审批标记缺失: {', '.join(risk_gaps)}"
    if approval_ok:
        detail += "均已纳入审批策略"
    add("approval_policy", "写工具审批策略覆盖", approval_ok, detail)

    # 5) Worker 在线
    add(
        "workers_online",
        "执行 Worker 在线",
        workers["online"] > 0,
        f"在线 {workers['online']}/{workers['total']}"
        + ("" if workers["online"] else "（未检测到在线 Worker；单进程/开发环境可忽略）"),
    )

    # 6) MCP 可用性
    mcp = _mcp_check()
    add("mcp_status", "Playwright MCP 可用", bool(mcp.get("ok")), str(mcp.get("detail") or ""))

    failed = [c for c in checks if not c["ok"]]
    ok = not failed
    summary = (
        f"共 {len(checks)} 项检查，全部通过。"
        if ok
        else f"共 {len(checks)} 项检查，{len(failed)} 项需关注：{'、'.join(c['label'] for c in failed)}。"
    )
    suggestions = [f"{c['label']}：{c['detail']}" for c in failed]
    model_name = str(getattr(row, "model", "") or "") or None
    source = "rule"

    if use_llm:
        try:
            from app.services.llm_json import LLMUnavailable, call_json

            payload = {
                "project_id": project_id,
                "ok": ok,
                "checks": [{"id": c["id"], "label": c["label"], "ok": c["ok"], "detail": c["detail"]} for c in checks],
            }
            data = await call_json(SETTINGS_SYSTEM, payload, agent_type="execution", timeout_s=20, retries=0)
            if isinstance(data, dict):
                llm_summary = str(data.get("summary") or "").strip()
                llm_sugs = data.get("suggestions")
                if llm_summary:
                    summary = llm_summary[:800]
                if isinstance(llm_sugs, list):
                    cleaned = [str(x).strip()[:300] for x in llm_sugs if str(x).strip()]
                    if cleaned:
                        suggestions = cleaned[:8]
                source = "llm"
        except LLMUnavailable as exc:
            logger.info("设置体检 LLM 不可用，回落规则解读: %s", exc)
        except Exception as exc:  # noqa: BLE001
            logger.warning("设置体检 LLM 解读失败，回落规则: %s", _sanitize_error(exc))

    return {
        "ok": ok,
        "checks": checks,
        "summary": summary,
        "suggestions": suggestions,
        "source": source,
        "model": model_name,
        "generated_at": tz_now().isoformat(),
    }


# ── 总览 / 更新 ──────────────────────────────────────────────────────────


async def settings_overview(db, user, *, project_id: int | None = None) -> dict:
    """设置总览（仅 admin）：模型、Profile 元数据、工具目录、Worker、最近变更。"""
    await _resolve_admin(db, user)
    if project_id is not None:
        from app.services.access import ensure_project_access

        ensure_project_access(user, int(project_id))
        project_id = int(project_id)

    from app.db_models import AgentProfile
    from app.services.agent_harness import seed_builtin_profiles

    row = await _get_ai_row(db)
    await seed_builtin_profiles(db)
    profiles = (await db.execute(select(AgentProfile).order_by(AgentProfile.id))).scalars().all()
    profiles_data = [_profile_admin_dict(p) for p in profiles]
    workers = await _workers_summary(db)
    recent = await list_changes(db, limit=10)
    return {
        "ai": _ai_payload(row),
        "profiles": profiles_data,
        "tools": _tool_catalog(profiles),
        "workers": workers,
        "recent_changes": recent,
        "generated_at": tz_now().isoformat(),
    }


def _ai_current_values(row) -> dict:
    if row is None:
        return {
            "model": "", "api_base": "", "temperature": 0.1,
            "max_context_tokens": 131072, "enable_thinking": True, "api_key": "",
        }
    return {
        "model": str(getattr(row, "model", "") or ""),
        "api_base": str(getattr(row, "api_base", "") or ""),
        "temperature": getattr(row, "temperature", 0.1),
        "max_context_tokens": getattr(row, "max_context_tokens", 131072),
        "enable_thinking": bool(getattr(row, "enable_thinking", True)),
        "api_key": str(getattr(row, "api_key", "") or ""),
    }


def _masked_values(values: dict) -> dict:
    data = dict(values)
    data["api_key"] = MASK if data.pop("api_key", "") else ""
    return data


def _validate_ai_patch(current: dict, patch: dict) -> tuple[dict, list[str]]:
    """按 patch 校验并返回新值（不落库）；密钥只进不出。"""
    if not isinstance(patch, dict):
        raise HTTPException(status_code=422, detail="patch 必须是对象")
    unknown = sorted(set(patch) - _AI_ALLOWED)
    if unknown:
        raise HTTPException(status_code=422, detail=f"不支持的字段: {', '.join(unknown)}")
    out = dict(current)
    changed: list[str] = []
    if "model" in patch:
        value = _as_str(patch["model"], "model", allow_empty=False, max_len=255)
        if out["model"] != value:
            out["model"] = value
            changed.append("model")
    if "api_base" in patch:
        value = _as_str(patch["api_base"], "api_base", allow_empty=False, max_len=500)
        if out["api_base"] != value:
            out["api_base"] = value
            changed.append("api_base")
    if "temperature" in patch:
        value = _as_float(patch["temperature"], "temperature")
        if not (0.0 <= value <= 2.0):
            raise HTTPException(status_code=422, detail="temperature 必须在 0–2 之间")
        if out["temperature"] != value:
            out["temperature"] = value
            changed.append("temperature")
    if "max_context_tokens" in patch:
        value = _as_int(patch["max_context_tokens"], "max_context_tokens")
        if not (1024 <= value <= 2_000_000):
            raise HTTPException(status_code=422, detail="max_context_tokens 必须在 1024–2000000 之间")
        if out["max_context_tokens"] != value:
            out["max_context_tokens"] = value
            changed.append("max_context_tokens")
    if "enable_thinking" in patch:
        value = patch["enable_thinking"]
        if not isinstance(value, bool):
            raise HTTPException(status_code=422, detail="enable_thinking 必须是布尔值")
        if bool(out["enable_thinking"]) != value:
            out["enable_thinking"] = value
            changed.append("enable_thinking")
    if "api_key" in patch:
        raw = patch["api_key"]
        if raw is None or raw == MASK:
            pass
        elif not isinstance(raw, str):
            raise HTTPException(status_code=422, detail="api_key 必须是字符串")
        else:
            value = raw.strip()
            if not value:
                raise HTTPException(status_code=422, detail="api_key 不能为空字符串")
            if out["api_key"] != value:
                out["api_key"] = value
                changed.append("api_key")
    return out, changed


async def preview_ai_update(db, user, *, patch: dict) -> dict:
    """AI 配置更新预演：不写库、不回显密钥；返回打码前后快照与变更字段。"""
    await _resolve_admin(db, user)
    row = await _get_ai_row(db)
    current = _ai_current_values(row)
    before = _masked_values(current)
    after_values, changed = _validate_ai_patch(current, patch)
    complete, missing = _ai_fields_complete(SimpleNamespace(**after_values))
    if not complete:
        raise HTTPException(status_code=422, detail=f"AI 配置不完整，缺少: {', '.join(missing)}")
    after = _masked_values(after_values)
    return {"before": before, "after": after, "changed": changed}


async def update_ai_config(db, user, *, patch: dict, session_id: str | None = None) -> dict:
    """更新全局 AI 配置（admin）；密钥只写不读，变更记录打码。"""
    await _resolve_admin(db, user)
    from app.db_models import AIConfig
    from app.gen.model_client import invalidate_ai_config_cache
    from app.agent_resolver import invalidate_agent_cache

    row = await _get_ai_row(db)
    current = _ai_current_values(row)
    before = _masked_values(current)
    after_values, changed = _validate_ai_patch(current, patch)
    complete, missing = _ai_fields_complete(SimpleNamespace(**after_values))
    if not complete:
        raise HTTPException(status_code=422, detail=f"AI 配置不完整，缺少: {', '.join(missing)}")
    after = _masked_values(after_values)
    if not changed:
        return {"ai": _ai_payload(row), "changed": [], "before": before, "after": after}
    if row is None:
        row = AIConfig(id=1, model="", api_key="", api_base="")
        db.add(row)
    for field, value in after_values.items():
        setattr(row, field, value)
    row.updated_at = tz_now()
    await db.flush()
    try:
        await record_change(
            db,
            project_id=None,
            entity_type="ai_config",
            entity_id="1",
            action="update",
            session_id=session_id,
            summary=("更新 AI 配置：" + ("、".join(changed) if changed else "无变化"))[:2000],
            before=before,
            after=after,
            user_id=getattr(user, "id", None),
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    try:
        await db.refresh(row)
    except Exception:  # noqa: BLE001
        pass
    try:
        invalidate_ai_config_cache()
        invalidate_agent_cache()
    except Exception:  # noqa: BLE001
        logger.debug("AI 配置缓存失效调用失败", exc_info=True)
    return {"ai": _ai_payload(row), "changed": changed, "before": before, "after": after}


def _profile_patch_after(current: dict, patch: dict) -> tuple[dict, list[str]]:
    if not isinstance(patch, dict):
        raise HTTPException(status_code=422, detail="patch 必须是对象")
    disallowed = sorted(set(patch) & _PROFILE_READONLY)
    if disallowed:
        raise HTTPException(status_code=422, detail=f"不允许修改字段: {', '.join(disallowed)}")
    unknown = sorted(set(patch) - _PROFILE_ALLOWED)
    if unknown:
        raise HTTPException(status_code=422, detail=f"不支持的字段: {', '.join(unknown)}")
    out = dict(current)
    changed: list[str] = []
    if "display_name" in patch:
        value = _as_str(patch["display_name"], "display_name", allow_empty=False, max_len=128)
        if out.get("display_name", "") != value:
            out["display_name"] = value
            changed.append("display_name")
    if "description" in patch:
        value = _as_str(patch["description"], "description", max_len=2000)
        if (out.get("description") or "") != value:
            out["description"] = value
            changed.append("description")
    if "system_prompt" in patch:
        value = _as_str(patch["system_prompt"], "system_prompt", max_len=20000)
        if (out.get("system_prompt") or "") != value:
            out["system_prompt"] = value
            changed.append("system_prompt")
    if "tool_allowlist" in patch:
        value = _validate_tool_list(patch["tool_allowlist"], "tool_allowlist")
        if list(out.get("tool_allowlist") or []) != value:
            out["tool_allowlist"] = value
            changed.append("tool_allowlist")
    if "approval_tools" in patch:
        value = _validate_tool_list(patch["approval_tools"], "approval_tools")
        if list(out.get("approval_tools") or []) != value:
            out["approval_tools"] = value
            changed.append("approval_tools")
    if "max_turns" in patch:
        value = _as_int(patch["max_turns"], "max_turns")
        if not (1 <= value <= 200):
            raise HTTPException(status_code=422, detail="max_turns 必须在 1–200 之间")
        if out.get("max_turns") != value:
            out["max_turns"] = value
            changed.append("max_turns")
    if "max_tool_calls" in patch:
        value = _as_int(patch["max_tool_calls"], "max_tool_calls")
        if not (1 <= value <= 500):
            raise HTTPException(status_code=422, detail="max_tool_calls 必须在 1–500 之间")
        if out.get("max_tool_calls") != value:
            out["max_tool_calls"] = value
            changed.append("max_tool_calls")
    if "timeout_s" in patch:
        value = _as_int(patch["timeout_s"], "timeout_s")
        if not (30 <= value <= 7200):
            raise HTTPException(status_code=422, detail="timeout_s 必须在 30–7200 之间")
        if out.get("timeout_s") != value:
            out["timeout_s"] = value
            changed.append("timeout_s")
    return out, changed


async def preview_profile_update(db, user, profile_id: int, *, patch: dict) -> dict:
    await _resolve_admin(db, user)
    from app.db_models import AgentProfile

    row = await db.get(AgentProfile, _as_int(profile_id, "profile_id"))
    if row is None:
        raise HTTPException(status_code=404, detail="Agent Profile 不存在")
    before = _profile_change_snapshot(row)
    after, changed = _profile_patch_after(before, patch)
    return {"before": before, "after": after, "changed": changed}


async def update_profile(
    db,
    user,
    profile_id: int,
    *,
    patch: dict,
    session_id: str | None = None,
) -> dict:
    """更新 Profile（admin）；校验工具名，记录打码前后变更。"""
    await _resolve_admin(db, user)
    from app.db_models import AgentProfile

    row = await db.get(AgentProfile, _as_int(profile_id, "profile_id"))
    if row is None:
        raise HTTPException(status_code=404, detail="Agent Profile 不存在")
    before = _profile_change_snapshot(row)
    after, changed = _profile_patch_after(before, patch)
    for field, value in after.items():
        setattr(row, field, value)
    row.updated_at = tz_now()
    await db.flush()
    try:
        await record_change(
            db,
            project_id=None,
            entity_type="profile",
            entity_id=str(row.id),
            action="update",
            session_id=session_id,
            summary=(f"更新 Profile「{row.name}」：" + ("、".join(changed) if changed else "无变化"))[:2000],
            before=before,
            after=after,
            user_id=getattr(user, "id", None),
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    try:
        await db.refresh(row)
    except Exception:  # noqa: BLE001
        pass
    data = _profile_admin_dict(row)
    data["system_prompt"] = row.system_prompt or ""
    return {"profile": data, "changed": changed, "before": before, "after": after}


async def worker_status(db, user) -> dict:
    """Worker/队列/客户端节点状态（admin）。无数据返回空列表，不造假。"""
    await _resolve_admin(db, user)
    return {
        "workers": await _workers_summary(db),
        "queue": await _queue_summary(db),
        "agents": await _agents_summary(db),
        "generated_at": tz_now().isoformat(),
    }
