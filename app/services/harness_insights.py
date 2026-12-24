"""098 Harness 洞察服务：页面摘要（规则 + LLM 缓存）与批次分析。

- 读路径（refresh=False）永远不调用大模型：命中未过期缓存直接返回；缓存过期
  返回旧值 + `stale=True`；无缓存时给出确定性规则摘要。
- `refresh=True` 才调用 `call_json`；失败/超时/无模型一律回落规则摘要。
- 批次分析缓存在 `harness_insights`（kind='batch_analysis'），LLM 产出的失败项
  仅保留证据中真实存在的 run_id，不编造证据引用。
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select

from app.db_models import (
    AIConfig,
    AgentApproval,
    AgentSession,
    HarnessInsight,
    Project,
    RunBatch,
    TestCase,
    TestRun,
)
from app.services import llm_json
from app.services.access import allowed_project_ids, can_access_project, ensure_project_access
from app.services.llm_json import LLMUnavailable, call_json
from app.tz import now as tz_now

logger = logging.getLogger(__name__)

SURFACES = ("tasks", "assets", "execution", "reports", "settings")
DIGEST_TTL_SECONDS = 300
ANALYSIS_TTL_SECONDS = 1800
DIGEST_KIND = "digest"
ANALYSIS_KIND = "batch_analysis"


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _iso(dt: datetime | None) -> str | None:
    aware = _aware(dt)
    return aware.isoformat() if aware else None


def _row_fresh(row: HarnessInsight | None) -> bool:
    if row is None:
        return False
    exp = _aware(row.expires_at)
    return bool(exp and exp > tz_now())


def _ai_model_name(db) -> str | None:
    # 只读模型名，绝不读取/返回 api_key
    return None


async def _ai_model(db) -> str | None:
    cfg = await db.get(AIConfig, 1)
    return getattr(cfg, "model", None)


async def _accessible_projects(db, user) -> list[int]:
    allowed = allowed_project_ids(user)
    if allowed is not None:
        return [int(x) for x in allowed]
    rows = (await db.execute(select(Project.id).order_by(Project.id.asc()))).scalars().all()
    return [int(x) for x in rows]


def _project_filter(column, project_ids: list[int]):
    """构建 project 过滤；列表为空时返回永假条件。"""
    if not project_ids:
        return column.in_([-1])
    return column.in_(project_ids)


async def _get_cache(
    db, *, project_id: int, surface: str, entity_id: str, kind: str
) -> HarnessInsight | None:
    return (
        await db.execute(
            select(HarnessInsight).where(
                HarnessInsight.project_id == project_id,
                HarnessInsight.surface == surface,
                HarnessInsight.entity_id == entity_id,
                HarnessInsight.kind == kind,
            )
        )
    ).scalars().first()


async def _save_cache(
    db,
    *,
    project_id: int,
    surface: str,
    entity_id: str,
    kind: str,
    content: dict,
    source: str,
    model: str | None,
    ttl_seconds: int,
) -> HarnessInsight:
    now = tz_now()
    row = await _get_cache(db, project_id=project_id, surface=surface, entity_id=entity_id, kind=kind)
    if row is None:
        row = HarnessInsight(
            project_id=project_id,
            surface=surface,
            entity_id=entity_id,
            kind=kind,
            content=content,
            source=source,
            model=model,
            generated_at=now,
            expires_at=now.replace(microsecond=0),
        )
        db.add(row)
    row.content = content
    row.source = source
    row.model = model
    row.generated_at = now
    row.expires_at = now + _timedelta(ttl_seconds)
    await db.commit()
    await db.refresh(row)
    return row


def _timedelta(seconds: int):
    from datetime import timedelta

    return timedelta(seconds=seconds)


def _digest_payload(row: HarnessInsight | None, *, surface: str, project_id: int | None, stale: bool = False) -> dict:
    content = row.content if row is not None and isinstance(row.content, dict) else {}
    return {
        "surface": surface,
        "project_id": project_id,
        "summary": str(content.get("summary") or ""),
        "highlights": list(content.get("highlights") or []),
        "actions": list(content.get("actions") or []),
        "source": (row.source if row is not None else "rule") or "rule",
        "model": (row.model if row is not None else None),
        "generated_at": _iso(row.generated_at if row is not None else None),
        "stale": bool(stale),
    }


def _norm_actions(items: Any) -> list[dict]:
    out: list[dict] = []
    if not isinstance(items, list):
        return out
    for item in items[:8]:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        if not label:
            continue
        action: dict[str, Any] = {"label": label[:80]}
        for key in ("kind", "target", "tool", "reason"):
            if item.get(key) is not None:
                action[key] = str(item.get(key))[:200]
        if isinstance(item.get("args"), dict):
            action["args"] = item["args"]
        out.append(action)
    return out


def _normalize_digest(raw: Any, rule: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    summary = str(raw.get("summary") or "").strip()
    if not summary:
        return None
    highlights = [str(x).strip()[:240] for x in (raw.get("highlights") or []) if str(x).strip()][:6]
    actions = _norm_actions(raw.get("actions")) or list(rule.get("actions") or [])
    return {"summary": summary[:1200], "highlights": highlights, "actions": actions}


# ── 规则摘要 ──────────────────────────────────────────────────────────


async def _rule_tasks(db, *, project_ids: list[int]) -> dict:
    session_rows = (
        await db.execute(select(AgentSession).where(_project_filter(AgentSession.project_id, project_ids)))
    ).scalars().all()
    status_counts = Counter(str(s.status or "") for s in session_rows)
    running = status_counts.get("running", 0) + status_counts.get("stopping", 0)
    waiting = status_counts.get("waiting_approval", 0)
    queued = status_counts.get("queued", 0)
    pending = 0
    if session_rows:
        session_ids = [s.id for s in session_rows]
        pending = (
            await db.execute(
                select(func.count(AgentApproval.id)).where(
                    AgentApproval.status == "pending", AgentApproval.session_id.in_(session_ids)
                )
            )
        ).scalar_one()
    recent = (
        await db.execute(
            select(RunBatch)
            .where(_project_filter(RunBatch.project_id, project_ids))
            .order_by(RunBatch.id.desc())
            .limit(5)
        )
    ).scalars().all()
    failed_batches = sum(1 for b in recent if b.status in ("failed", "partial"))
    highlights = [
        f"会话：运行中 {running}，待审批 {waiting}，排队 {queued}",
        f"待处理审批 {pending} 项；最近批次 {len(recent)} 个，其中失败/部分通过 {failed_batches} 个",
    ]
    actions: list[dict] = []
    if pending:
        actions.append({"label": "处理待审批", "kind": "navigate", "target": "/harness/approvals", "reason": f"{pending} 项待审批"})
    if running or waiting:
        actions.append({"label": "查看运行中会话", "kind": "navigate", "target": "/harness/tasks", "reason": "有会话正在运行"})
    if recent:
        actions.append({"label": "查看最近报告", "kind": "navigate", "target": f"/harness/reports/{recent[0].id}", "reason": "最近批次报告"})
    summary = f"当前 {len(project_ids)} 个项目：运行中 {running} 个会话，{pending} 项待审批；最近 {len(recent)} 个批次中有 {failed_batches} 个需要关注。"
    return {"summary": summary, "highlights": highlights, "actions": actions[:3]}


async def _rule_cases(db, *, project_ids: list[int], user) -> dict:
    from app.services.harness_assets import case_health

    totals = {"total": 0, "ui": 0, "api": 0, "functional": 0, "no_assert": 0, "no_steps": 0, "failing": 0}
    for pid in project_ids[:20]:
        try:
            health = await case_health(db, pid, user=user)
        except HTTPException:
            continue
        totals["total"] += int(health.get("total") or 0)
        by_kind = health.get("by_kind") or {}
        for kind in ("ui", "api", "functional"):
            totals[kind] += int(by_kind.get(kind) or 0)
        totals["no_assert"] += int(health.get("cases_without_assertions") or 0)
        totals["no_steps"] += int(health.get("cases_without_steps") or 0)
        totals["failing"] += int(health.get("recently_failing") or 0)
    highlights = [
        f"共 {totals['total']} 条用例：UI {totals['ui']} / 接口 {totals['api']} / 功能 {totals['functional']}",
        f"缺断言 {totals['no_assert']} 条、缺步骤 {totals['no_steps']} 条；近 7 天失败 {totals['failing']} 次",
    ]
    actions: list[dict] = []
    if totals["no_assert"]:
        actions.append({"label": "补充断言", "kind": "navigate", "target": "/harness/assets", "reason": f"{totals['no_assert']} 条用例缺少断言"})
    if totals["failing"]:
        actions.append({"label": "查看失败用例", "kind": "navigate", "target": "/harness/reports", "reason": "近 7 天有失败记录"})
    summary = (
        f"用例资产 {totals['total']} 条：UI {totals['ui']} / 接口 {totals['api']} / 功能 {totals['functional']}；"
        f"缺断言 {totals['no_assert']} 条，近 7 天失败 {totals['failing']} 次。"
    )
    return {"summary": summary, "highlights": highlights, "actions": actions[:3]}


async def _rule_execution(db, *, project_ids: list[int], user, project_id: int | None) -> dict:
    from app.services.harness_execution import resource_status

    batches = (
        await db.execute(
            select(RunBatch)
            .where(_project_filter(RunBatch.project_id, project_ids))
            .order_by(RunBatch.id.desc())
            .limit(20)
        )
    ).scalars().all()
    running = [b for b in batches if b.status == "running"]
    queued = [b for b in batches if b.status == "pending"]
    resources = await resource_status(db, user, project_id)
    highlights = [
        f"运行中批次 {len(running)} 个，等待执行 {len(queued)} 个",
        f"在线客户端 {resources.get('workers_online', 0)}/{resources.get('workers_total', 0)}，队列运行 {resources.get('queue_running', 0)} / 排队 {resources.get('queue_queued', 0)}",
    ]
    actions: list[dict] = []
    if running:
        actions.append({"label": "查看运行现场", "kind": "navigate", "target": f"/harness/execution/{running[0].id}", "reason": "有批次正在运行"})
    actions.append({"label": "执行用例", "kind": "navigate", "target": "/harness/execution", "reason": "选择用例并预演执行计划"})
    summary = (
        f"当前执行：运行中批次 {len(running)} 个，等待 {len(queued)} 个；"
        f"在线客户端 {resources.get('workers_online', 0)}/{resources.get('workers_total', 0)}，队列运行 {resources.get('queue_running', 0)} / 排队 {resources.get('queue_queued', 0)}。"
    )
    return {"summary": summary, "highlights": highlights, "actions": actions[:3]}


async def _rule_reports(db, *, project_ids: list[int]) -> dict:
    batches = (
        await db.execute(
            select(RunBatch)
            .where(_project_filter(RunBatch.project_id, project_ids))
            .order_by(RunBatch.id.desc())
            .limit(20)
        )
    ).scalars().all()
    failed = sum(1 for b in batches if b.status in ("failed", "partial"))
    kinds: Counter = Counter()
    for batch in batches:
        summary = batch.failure_summary if isinstance(batch.failure_summary, dict) else {}
        kinds.update({str(k): int(v or 0) for k, v in summary.items() if isinstance(v, (int, float))})
    top = "、".join(f"{k} {v}" for k, v in kinds.most_common(3)) or "暂无失败分类"
    latest = batches[0] if batches else None
    highlights = [
        f"最近 {len(batches)} 个批次中失败/部分通过 {failed} 个",
        f"失败分类汇总：{top}",
    ]
    actions: list[dict] = []
    if failed:
        actions.append({"label": "分析最近失败批次", "kind": "navigate", "target": "/harness/reports", "reason": f"{failed} 个批次存在失败"})
    if latest:
        actions.append({"label": "打开最新报告", "kind": "navigate", "target": f"/harness/reports/{latest.id}", "reason": "最近批次"})
    summary = f"报告域：最近 {len(batches)} 个批次中 {failed} 个失败/部分通过；{top}。"
    return {"summary": summary, "highlights": highlights, "actions": actions[:3]}


async def _rule_settings(db, *, user) -> dict:
    cfg = await db.get(AIConfig, 1)
    profiles = (await db.execute(select(AgentProfile))).scalars().all() if False else []
    from app.db_models import AgentProfile as _Profile

    profiles = (await db.execute(select(_Profile))).scalars().all()
    from app.db_models import WorkerHeartbeat

    workers = (await db.execute(select(WorkerHeartbeat))).scalars().all()
    online = sum(1 for w in workers if str(getattr(w, "status", "live")) != "dead")
    ai_ready = bool(cfg and cfg.model and cfg.api_base and cfg.api_key)
    highlights = [
        f"AI 配置：{'已配置' if ai_ready else '未配置完整'}（{getattr(cfg, 'model', '') if cfg else '无模型'}）",
        f"Profile {len(profiles)} 个；执行 Worker 在线 {online}/{len(workers)}",
    ]
    actions: list[dict] = []
    if not ai_ready:
        actions.append({"label": "配置 AI 模型", "kind": "navigate", "target": "/harness/settings", "reason": "模型配置不完整"})
    actions.append({"label": "运行系统体检", "kind": "navigate", "target": "/harness/settings", "reason": "检查模型、Profile 与 Worker"})
    summary = f"系统设置：模型 {'已配置' if ai_ready else '未配置完整'}，{len(profiles)} 个 Profile，{online}/{len(workers)} 个 Worker 在线。"
    return {"summary": summary, "highlights": highlights, "actions": actions[:3]}


async def _rule_digest(db, *, project_id: int | None, surface: str, user) -> dict:
    if surface == "settings":
        return await _rule_settings(db, user=user)
    project_ids = [int(project_id)] if project_id is not None else await _accessible_projects(db, user)
    if surface == "tasks":
        return await _rule_tasks(db, project_ids=project_ids)
    if surface == "assets":
        return await _rule_cases(db, project_ids=project_ids, user=user)
    if surface == "execution":
        return await _rule_execution(db, project_ids=project_ids, user=user, project_id=project_id)
    if surface == "reports":
        return await _rule_reports(db, project_ids=project_ids)
    raise HTTPException(status_code=422, detail="surface 不合法")


DIGEST_SYSTEM = (
    "你是 VoyanTest Harness 的测试运营分析助手。根据给定的页面数据输出简洁中文 JSON："
    '{"summary":"2-3 句摘要","highlights":["要点1","要点2"],"actions":[{"label":"建议动作","kind":"navigate|tool","target":"路径或工具名","reason":"依据"}]}。'
    "只能基于提供的数据，不要编造数字；actions 不超过 3 条。"
)


async def get_page_digest(
    db,
    *,
    project_id: int | None,
    surface: str,
    user,
    refresh: bool = False,
) -> dict:
    """获取页面洞察摘要；读路径不调 LLM，refresh=True 才刷新。"""
    surface = str(surface or "tasks").strip()
    # 兼容旧名 cases：对外统一为 assets（与会话 surface 一致）
    if surface == "cases":
        surface = "assets"
    if surface not in SURFACES:
        raise HTTPException(status_code=422, detail="surface 不合法")
    if surface == "settings" and getattr(user, "role", None) != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    if project_id is not None and surface != "settings":
        ensure_project_access(user, project_id)
        project_id = int(project_id)

    cache_project = int(project_id) if project_id is not None else 0
    cacheable = project_id is not None or getattr(user, "role", None) == "admin"
    row = await _get_cache(db, project_id=cache_project, surface=surface, entity_id="", kind=DIGEST_KIND) if cacheable else None
    if row is not None and _row_fresh(row):
        if not refresh:
            return _digest_payload(row, surface=surface, project_id=project_id)
    elif row is not None and not refresh:
        # 有旧值但过期：读路径不调 LLM、不阻塞，返回旧值 + stale
        return _digest_payload(row, surface=surface, project_id=project_id, stale=True)

    rule = await _rule_digest(db, project_id=project_id, surface=surface, user=user)
    if not refresh:
        # 读路径不落库：规则摘要成本低，只有模型产出才值得缓存（避免把规则结果当成新鲜缓存）
        return {
            "surface": surface,
            "project_id": project_id,
            **{k: rule.get(k) for k in ("summary", "highlights", "actions")},
            "source": "rule",
            "model": None,
            "generated_at": tz_now().isoformat(),
            "stale": False,
        }

    # refresh=True：调用 LLM（≤20s）；失败回落规则摘要
    data = rule
    source = "rule"
    model_name = None
    try:
        cfg_model = await _ai_model(db)
        llm = await call_json(
            DIGEST_SYSTEM,
            {"surface": surface, "project_id": project_id, "rule": rule},
            agent_type="execution",
            timeout_s=20,
            retries=0,
        )
        normalized = _normalize_digest(llm, rule)
        if normalized is not None:
            data = normalized
            source = "llm"
            model_name = cfg_model
    except LLMUnavailable as exc:
        logger.info("页面摘要 LLM 不可用，回落规则摘要: %s", exc)
    except Exception as exc:  # noqa: BLE001
        logger.warning("页面摘要 LLM 刷新失败，回落规则摘要: %s", exc)

    if cacheable and source == "llm":
        saved = await _save_cache(
            db,
            project_id=cache_project,
            surface=surface,
            entity_id="",
            kind=DIGEST_KIND,
            content=data,
            source=source,
            model=model_name,
            ttl_seconds=DIGEST_TTL_SECONDS,
        )
        return _digest_payload(saved, surface=surface, project_id=project_id, stale=False)
    return {
        "surface": surface,
        "project_id": project_id,
        **{k: data.get(k) for k in ("summary", "highlights", "actions")},
        "source": source,
        "model": model_name,
        "generated_at": tz_now().isoformat(),
        "stale": False,
    }


# ── 批次分析 ──────────────────────────────────────────────────────────


async def _batch_or_404(db, user, batch_id: int) -> RunBatch:
    try:
        bid = int(batch_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=404, detail="批次不存在") from None
    batch = await db.get(RunBatch, bid)
    if batch is None or not can_access_project(user, batch.project_id):
        raise HTTPException(status_code=404, detail="批次不存在")
    return batch


async def _batch_run_rows(db, batch_id: int) -> list[tuple[Any, Any]]:
    return list(
        (
            await db.execute(
                select(TestRun, TestCase)
                .outerjoin(TestCase, TestCase.id == TestRun.case_id)
                .where(TestRun.batch_id == batch_id)
                .order_by(TestRun.id.asc())
            )
        ).all()
    )


def _run_public(run: TestRun, case: TestCase | None) -> dict:
    return {
        "run_id": int(run.id),
        "id": int(run.id),
        "case_id": run.case_id,
        "case_name": (case.name if case else None) or getattr(run, "display_name", None) or "自定义请求",
        "case_kind": getattr(case, "case_kind", None) if case else None,
        "status": run.status,
        "failure_kind": getattr(run, "failure_kind", None),
        "failure_reason": getattr(run, "failure_reason", None),
        "duration": getattr(run, "duration", None),
        "report_path": getattr(run, "report_path", None),
    }


_SUGGESTION_BY_KIND = {
    "env": "确认目标服务/环境可访问、网络与启动状态后重跑。",
    "auth": "检查登录态、Cookie/Token 是否过期，更新鉴权配置或 storage_state。",
    "data": "核对测试数据、字段值与幂等性，必要时修正断言或准备数据。",
    "assertion": "核对断言期望值与被测接口/页面的实际响应是否一致。",
    "locator": "更新元素定位器或等待条件，检查页面结构变化。",
    "script": "检查脚本/编译产物与运行日志，修复执行脚本错误。",
    "unknown": "查看失败步骤与日志，补充证据后再判断根因。",
}


def _rule_analysis(batch: RunBatch, rows: list[tuple[Any, Any]]) -> dict:
    failed_rows = [(r, c) for r, c in rows if str(r.status or "").lower() in ("failed", "error")]
    total = len(rows)
    failed = len(failed_rows)
    summary = batch.failure_summary if isinstance(batch.failure_summary, dict) else {}
    kinds = {str(k): int(v or 0) for k, v in summary.items() if isinstance(v, (int, float))}
    if failed_rows:
        kinds = kinds or dict(Counter(str(getattr(r, "failure_kind", None) or "unknown") for r, _ in failed_rows))
    failures = []
    for run, case in failed_rows[:20]:
        kind = str(getattr(run, "failure_kind", None) or "unknown")
        failures.append(
            {
                "run_id": int(run.id),
                "case_name": (case.name if case else None) or getattr(run, "display_name", None) or "自定义请求",
                "failure_kind": kind,
                "root_cause": str(getattr(run, "failure_reason", None) or "未记录失败原因")[:800],
                "suggestion": _SUGGESTION_BY_KIND.get(kind, _SUGGESTION_BY_KIND["unknown"]),
                "evidence_ids": [f"run:{int(run.id)}"],
            }
        )
    actions: list[dict] = []
    if failed:
        actions.append({"label": "把失败场景转成回归用例", "tool": "platform_report_to_case", "args": {"batch_id": batch.id}, "reason": "沉淀失败场景"})
        actions.append({"label": "生成缺陷报告", "tool": "platform_report_to_defect", "args": {"batch_id": batch.id}, "reason": "需要缺陷跟踪时"})
    kind_text = "、".join(f"{k} {v}" for k, v in Counter(kinds).most_common(4)) or "无失败分类"
    if failed:
        verdict = f"批次 #{batch.id} 共 {total} 条，失败 {failed} 条；失败分类：{kind_text}。"
    else:
        verdict = f"批次 #{batch.id} 共 {total} 条，未发现失败用例。"
    return {
        "batch_id": int(batch.id),
        "verdict": verdict,
        "failures": failures,
        "actions": actions,
        "confidence": 0.65 if failed else 0.9,
        "source": "rule",
        "model": None,
    }


ANALYSIS_SYSTEM = (
    "你是 VoyanTest Harness 的失败分析助手。根据批次统计与真实失败 run 列表输出中文 JSON："
    '{"verdict":"总体结论","failures":[{"run_id":整数,"root_cause":"根因判断","suggestion":"可执行建议"}],'
    '"actions":[{"label":"动作","tool":"可选工具名","args":{},"reason":"依据"}],"confidence":0.0}。'
    "failures 只能引用输入中出现的 run_id；不得编造 run_id、证据或数字；根因不明确时说明需要人工核查。"
)


def _sanitize_analysis(raw: Any, rule: dict, rows: list[tuple[Any, Any]]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    verdict = str(raw.get("verdict") or "").strip()
    if not verdict:
        return None
    by_run = {int(r.id): (r, c) for r, c in rows}
    failures: list[dict] = []
    items = raw.get("failures")
    if isinstance(items, list):
        for item in items[:20]:
            if not isinstance(item, dict):
                continue
            try:
                run_id = int(item.get("run_id"))
            except (TypeError, ValueError):
                continue
            if run_id not in by_run:
                continue  # 不编造不存在的 run 证据
            run, case = by_run[run_id]
            kind = str(getattr(run, "failure_kind", None) or "unknown")
            failures.append(
                {
                    "run_id": run_id,
                    "case_name": (case.name if case else None) or getattr(run, "display_name", None) or "自定义请求",
                    "failure_kind": kind,
                    "root_cause": str(item.get("root_cause") or getattr(run, "failure_reason", None) or "")[:1200],
                    "suggestion": str(item.get("suggestion") or _SUGGESTION_BY_KIND.get(kind, _SUGGESTION_BY_KIND["unknown"]))[:800],
                    "evidence_ids": [f"run:{run_id}"],
                }
            )
    # 若未给出有效失败项但规则识别到失败，回落规则失败列表，避免丢证据
    if not failures and rule.get("failures"):
        failures = list(rule["failures"])
    actions = _norm_actions(raw.get("actions")) or list(rule.get("actions") or [])
    try:
        confidence = float(raw.get("confidence"))
    except (TypeError, ValueError):
        confidence = 0.7
    confidence = max(0.0, min(1.0, confidence))
    return {
        "batch_id": rule.get("batch_id"),
        "verdict": verdict[:1200],
        "failures": failures,
        "actions": actions[:5],
        "confidence": confidence,
        "source": "llm",
        "model": None,
    }


def _analysis_payload(row: HarnessInsight | None, *, batch_id: int, stale: bool = False, rule: dict | None = None) -> dict:
    content = row.content if row is not None and isinstance(row.content, dict) else (rule or {})
    return {
        "batch_id": int(batch_id),
        "verdict": str(content.get("verdict") or ""),
        "failures": list(content.get("failures") or []),
        "actions": list(content.get("actions") or []),
        "confidence": content.get("confidence"),
        "source": (row.source if row is not None else content.get("source") or "rule"),
        "model": row.model if row is not None else None,
        "generated_at": _iso(row.generated_at if row is not None else None) or tz_now().isoformat(),
        "stale": bool(stale),
    }


async def analyse_batch(db, *, batch_id: int, user, refresh: bool = False) -> dict:
    """批次失败分析：默认读缓存/规则；refresh=True 才调用 LLM。"""
    batch = await _batch_or_404(db, user, batch_id)
    rows = await _batch_run_rows(db, batch.id)
    rule = _rule_analysis(batch, rows)
    row = await _get_cache(
        db, project_id=int(batch.project_id or 0), surface="reports", entity_id=str(batch.id), kind=ANALYSIS_KIND
    )
    if row is not None and _row_fresh(row) and not refresh:
        return _analysis_payload(row, batch_id=batch.id)
    if row is not None and not refresh:
        return _analysis_payload(row, batch_id=batch.id, stale=True)
    if not refresh:
        # 读路径只返回规则摘要，不写缓存；显式 refresh 成功产出模型分析后才缓存
        return _analysis_payload(None, batch_id=batch.id, rule=rule)

    data = rule
    model_name = None
    try:
        cfg_model = await _ai_model(db)
        evidence = {
            "batch": {
                "id": batch.id,
                "name": batch.name,
                "status": batch.status,
                "total_cases": batch.total_cases,
                "passed": batch.passed,
                "failed": batch.failed,
                "failure_summary": batch.failure_summary or {},
            },
            "failed_runs": rule.get("failures") or [],
            "rule_verdict": rule.get("verdict"),
        }
        llm = await call_json(
            ANALYSIS_SYSTEM,
            evidence,
            agent_type="execution",
            timeout_s=20,
            retries=0,
        )
        sanitized = _sanitize_analysis(llm, rule, rows)
        if sanitized is not None:
            sanitized["model"] = cfg_model
            data = sanitized
            model_name = cfg_model
    except LLMUnavailable as exc:
        logger.info("批次 %s 分析 LLM 不可用，回落规则摘要: %s", batch.id, exc)
    except Exception as exc:  # noqa: BLE001
        logger.warning("批次 %s LLM 分析失败，回落规则摘要: %s", batch.id, exc)

    if data.get("source") == "llm":
        saved = await _save_cache(
            db,
            project_id=int(batch.project_id or 0),
            surface="reports",
            entity_id=str(batch.id),
            kind=ANALYSIS_KIND,
            content=data,
            source="llm",
            model=model_name,
            ttl_seconds=ANALYSIS_TTL_SECONDS,
        )
        return _analysis_payload(saved, batch_id=batch.id)
    return _analysis_payload(None, batch_id=batch.id, rule=data)


# ── 报告列表 / 详情 ───────────────────────────────────────────────────


async def report_list(
    db,
    user,
    *,
    project_id: int | None = None,
    page: int = 1,
    size: int = 20,
    status: str | None = None,
) -> dict:
    from app.services.report import ReportService

    data = await ReportService.get_batches(db, project_id, page, size, user, status=status)
    items = data.get("items") or []
    batch_ids = [int(item["id"]) for item in items]
    summaries: dict[int, dict] = {}
    analyses: dict[int, HarnessInsight] = {}
    if batch_ids:
        rows = (await db.execute(select(RunBatch).where(RunBatch.id.in_(batch_ids)))).scalars().all()
        summaries = {int(b.id): (b.failure_summary if isinstance(b.failure_summary, dict) else {}) for b in rows}
        insight_rows = (
            await db.execute(
                select(HarnessInsight).where(
                    HarnessInsight.kind == ANALYSIS_KIND,
                    HarnessInsight.entity_id.in_([str(x) for x in batch_ids]),
                )
            )
        ).scalars().all()
        analyses = {int(r.entity_id): r for r in insight_rows if str(r.entity_id).isdigit()}
    out_items = []
    for item in items:
        bid = int(item["id"])
        summary = summaries.get(bid) or {}
        kinds = sorted(
            {str(k): int(v or 0) for k, v in summary.items() if isinstance(v, (int, float))},
            key=lambda k: -int(summary.get(k) or 0),
        )
        insight = analyses.get(bid)
        latest = None
        if insight is not None and isinstance(insight.content, dict):
            latest = {
                "verdict": str(insight.content.get("verdict") or "")[:400],
                "confidence": insight.content.get("confidence"),
                "source": insight.source,
                "generated_at": _iso(insight.generated_at),
            }
        out_items.append({**item, "failure_kinds": kinds, "latest_analysis": latest})
    return {"total": data.get("total", 0), "page": data.get("page", 1), "size": data.get("size", size), "items": out_items}


async def report_detail(db, user, batch_id: int) -> dict:
    batch = await _batch_or_404(db, user, batch_id)
    rows = await _batch_run_rows(db, batch.id)
    runs = [_run_public(run, case) for run, case in rows]
    failed = [r for r in runs if str(r.get("status") or "").lower() in ("failed", "error")]
    analysis = await analyse_batch(db, batch_id=batch.id, user=user, refresh=False)
    project = await db.get(Project, batch.project_id) if batch.project_id else None
    return {
        "batch_id": int(batch.id),
        "id": int(batch.id),
        "name": batch.name or "",
        "project_id": batch.project_id,
        "project_name": getattr(project, "name", "") if project else "",
        "status": batch.status,
        "total_cases": batch.total_cases,
        "passed": batch.passed,
        "failed": batch.failed,
        "failure_summary": batch.failure_summary if isinstance(batch.failure_summary, dict) else {},
        "failed_runs": failed,
        "runs": runs,
        "analysis": analysis,
        "share_token": getattr(batch, "share_token", None),
        "created_at": _iso(batch.created_at),
        "started_at": _iso(batch.started_at),
        "finished_at": _iso(batch.finished_at),
    }


# ── 写动作（预演 + 应用） ──────────────────────────────────────────────


async def _failed_run_for_action(db, user, batch_id: int, run_id: Any = None) -> tuple[RunBatch, TestRun, TestCase | None]:
    batch = await _batch_or_404(db, user, batch_id)
    if run_id is not None and str(run_id) != "":
        try:
            rid = int(run_id)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="run_id 不合法") from None
        run = await db.get(TestRun, rid)
        if run is None or run.batch_id != batch.id:
            raise HTTPException(status_code=404, detail="运行记录不存在或不属于该批次")
        case = await db.get(TestCase, run.case_id) if run.case_id else None
        return batch, run, case
    rows = await _batch_run_rows(db, batch.id)
    for run, case in rows:
        if str(run.status or "").lower() in ("failed", "error"):
            return batch, run, case
    raise HTTPException(status_code=400, detail="该批次没有失败用例")


def _case_name_for_report(batch: RunBatch, run: TestRun, case: TestCase | None, name: str | None) -> str:
    base = case.name if case is not None else (getattr(run, "display_name", None) or "自定义请求")
    if name and str(name).strip():
        return str(name).strip()[:255]
    return f"回归 · {base} · 批次 {batch.id}"[:255]


async def preview_report_to_case(db, user, *, batch_id: int, run_id: Any = None, name: str | None = None, description: str | None = None) -> dict:
    batch, run, case = await _failed_run_for_action(db, user, batch_id, run_id)
    case_name = _case_name_for_report(batch, run, case, name)
    kind = (getattr(case, "case_kind", None) if case is not None else None) or "functional"
    reason = str(getattr(run, "failure_reason", None) or "未记录失败原因")
    desc = str(description or "").strip() or f"来源：批次 #{batch.id} / run #{run.id}；失败原因：{reason}"[:2000]
    changes = [
        {
            "action": "create",
            "entity_type": "case",
            "entity_id": None,
            "summary": f"新建回归用例「{case_name}」",
            "after": {
                "project_id": batch.project_id,
                "name": case_name,
                "case_kind": kind,
                "description": desc,
                "source_batch_id": int(batch.id),
                "source_run_id": int(run.id),
            },
        }
    ]
    return {
        "ok": True,
        "action": "create",
        "summary": f"将从批次 #{batch.id} 的失败 run #{run.id} 创建回归用例「{case_name}」",
        "before": {"case_id": None},
        "after": {"name": case_name, "case_kind": kind, "description": desc},
        "changes": changes,
        "preview": {
            "tool": "platform_report_to_case",
            "batch_id": int(batch.id),
            "run_id": int(run.id),
            "case_name": case_name,
            "case_kind": kind,
            "description": desc,
            "changes": changes,
        },
    }


async def report_to_case(
    db,
    user,
    *,
    batch_id: int,
    run_id: Any = None,
    name: str | None = None,
    description: str | None = None,
    session_id: str | None = None,
) -> dict:
    from app import models
    from app.crud import testcase as case_crud
    from app.services.harness_changes import record_change

    preview = await preview_report_to_case(db, user, batch_id=batch_id, run_id=run_id, name=name, description=description)
    info = preview["preview"]
    batch, run, case = await _failed_run_for_action(db, user, batch_id, run_id)
    kind = info["case_kind"]
    steps: list[models.TestStepCreatePayload] = []
    api_spec = None
    if kind == "api":
        raw_spec = getattr(case, "api_spec", None) if case is not None else None
        api_spec = raw_spec if isinstance(raw_spec, dict) else None
    else:
        raw_steps: list[Any] = []
        if case is not None:
            raw_steps = list(getattr(case, "steps", None) or [])
        for idx, step in enumerate(raw_steps[:100], start=1):
            desc = str(getattr(step, "description", "") or "").strip() or f"步骤 {idx}"
            steps.append(
                models.TestStepCreatePayload(
                    step_order=idx,
                    description=desc[:2000],
                    assertions=list(getattr(step, "assertions", None) or []),
                    structured_step=getattr(step, "structured_step", None),
                )
            )
    payload = models.TestCaseCreate(
        project_id=int(batch.project_id),
        name=info["case_name"],
        description=info["description"],
        case_kind=kind,
        tags=f"report:{batch.id}",
        priority="medium",
        api_spec=api_spec,
        steps=steps,
    )
    try:
        new_case = await case_crud.create_test_case(db, payload)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        raise HTTPException(status_code=400, detail=f"创建用例失败: {exc}") from exc
    await record_change(
        db,
        project_id=int(batch.project_id) if batch.project_id is not None else None,
        entity_type="case",
        entity_id=new_case.id,
        action="create",
        session_id=session_id,
        summary=f"报告批次 #{batch.id} 失败场景沉淀为用例 #{new_case.id}",
        before=None,
        after={"id": new_case.id, "name": new_case.name, "case_kind": kind, "source_batch_id": int(batch.id), "source_run_id": int(run.id)},
        user_id=getattr(user, "id", None),
    )
    await db.commit()
    return {
        "ok": True,
        "case_id": int(new_case.id),
        "name": new_case.name,
        "case_kind": kind,
        "from_batch_id": int(batch.id),
        "from_run_id": int(run.id),
        "summary": f"已从批次 #{batch.id} 创建回归用例 #{new_case.id}「{new_case.name}」",
    }


async def preview_report_to_defect(db, user, *, batch_id: int, run_id: Any = None, title: str | None = None) -> dict:
    batch, run, case = await _failed_run_for_action(db, user, batch_id, run_id)
    case_name = (case.name if case else None) or getattr(run, "display_name", None) or "自定义请求"
    title_text = str(title or "").strip() or f"[{case_name}] 执行失败"
    changes = [
        {
            "action": "create",
            "entity_type": "quality_defect",
            "entity_id": None,
            "summary": f"为失败 run #{run.id} 生成缺陷报告「{title_text}」",
            "after": {"batch_id": int(batch.id), "run_id": int(run.id), "title": title_text[:250]},
        }
    ]
    preview = {
        "tool": "platform_report_to_defect",
        "batch_id": int(batch.id),
        "run_id": int(run.id),
        "title": title_text[:250],
        "case_name": case_name,
        "changes": changes,
    }
    return {
        "ok": True,
        "action": "create",
        "summary": f"将为批次 #{batch.id} 的失败 run #{run.id} 生成缺陷报告",
        "before": {"analysis_id": None},
        "after": {"title": title_text[:250], "run_id": int(run.id)},
        "changes": changes,
        "preview": preview,
    }


async def report_to_defect(
    db,
    user,
    *,
    batch_id: int,
    run_id: Any = None,
    title: str | None = None,
    session_id: str | None = None,
) -> dict:
    from app.services.harness_changes import record_change
    from app.services.quality_defect import create_defect_report

    preview = await preview_report_to_defect(db, user, batch_id=batch_id, run_id=run_id, title=title)
    batch, run, _case = await _failed_run_for_action(db, user, batch_id, run_id)
    try:
        row, cached = await create_defect_report(
            db,
            project_id=int(batch.project_id),
            run_id=int(run.id),
            user_id=getattr(user, "id", None),
            force=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    result = row.result if isinstance(row.result, dict) else {}
    analysis_id = int(row.id)
    await record_change(
        db,
        project_id=int(batch.project_id) if batch.project_id is not None else None,
        entity_type="quality_defect",
        entity_id=analysis_id,
        action="defect",
        session_id=session_id,
        summary=f"批次 #{batch.id} 失败 run #{run.id} 生成缺陷报告 #{analysis_id}",
        before=None,
        after={"analysis_id": analysis_id, "run_id": int(run.id), "title": str(result.get("title") or preview["preview"]["title"])},
        user_id=getattr(user, "id", None),
    )
    await db.commit()
    return {
        "ok": True,
        "analysis_id": analysis_id,
        "run_id": int(run.id),
        "title": str(result.get("title") or preview["preview"]["title"]),
        "markdown": str(result.get("markdown") or ""),
        "evidence_url": f"/api/quality/defect-reports/{analysis_id}/evidence.zip",
        "cached": bool(cached),
        "summary": f"已生成缺陷报告 #{analysis_id}「{str(result.get('title') or preview['preview']['title'])}」",
    }


async def report_share_preview(db, user, *, batch_id: int) -> dict:
    batch = await _batch_or_404(db, user, batch_id)
    token = getattr(batch, "share_token", None)
    changes = [
        {
            "action": "share",
            "entity_type": "batch",
            "entity_id": str(batch.id),
            "summary": "生成/复用批次报告只读分享链接",
            "before": {"share_token": None if token else None, "shared": bool(token)},
            "after": {"shared": True},
        }
    ]
    return {
        "ok": True,
        "action": "share",
        "summary": "将生成只读分享链接（已有则复用）" if not token else "将复用已有只读分享链接",
        "before": {"shared": bool(token)},
        "after": {"shared": True},
        "changes": changes,
        "preview": {
            "tool": "platform_share_report",
            "batch_id": int(batch.id),
            "already_shared": bool(token),
            "changes": changes,
        },
    }


async def share_report(db, user, *, batch_id: int, session_id: str | None = None) -> dict:
    from app.services import harness_report as report_svc
    from app.services.harness_changes import record_change

    batch = await _batch_or_404(db, user, batch_id)
    token = await report_svc.get_or_create_share_token(db, batch=batch)
    await record_change(
        db,
        project_id=int(batch.project_id) if batch.project_id is not None else None,
        entity_type="batch",
        entity_id=str(batch.id),
        action="share",
        session_id=session_id,
        summary=f"生成/复用批次 #{batch.id} 报告分享链接",
        before=None,
        after={"batch_id": int(batch.id), "share_token": token[:8] + "…"},
        user_id=getattr(user, "id", None),
    )
    await db.commit()
    return {
        "ok": True,
        "batch_id": int(batch.id),
        "token": token,
        "url": f"/api/harness/share/{token}",
        "pdf_url": f"/api/harness/share/{token}/pdf",
        "summary": f"已生成批次 #{batch.id} 只读分享链接",
    }
