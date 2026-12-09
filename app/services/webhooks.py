# app/services/webhooks.py
# 082 计划 Webhook 通知：渠道签名、消息构造、批次完成分派
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from typing import Any
from urllib.parse import quote_plus

import httpx
from sqlalchemy import select

logger = logging.getLogger(__name__)

CHANNELS = {"dingtalk", "wecom", "feishu", "custom"}
NOTIFY_EVENTS = {"batch_finished"}
DEFAULT_NOTIFY_ON = ["batch_finished"]


# ---------------------------------------------------------------- 签名


def sign_dingtalk(secret: str, timestamp_ms: int) -> str:
    """钉钉自定义机器人加签：HmacSHA256(timestamp+"\n"+secret, secret)。"""
    string_to_sign = f"{timestamp_ms}\n{secret}"
    digest = hmac.new(secret.encode(), string_to_sign.encode(), hashlib.sha256).digest()
    return quote_plus(base64.b64encode(digest))


def sign_feishu(secret: str, timestamp_s: int) -> str:
    """飞书自定义机器人加签：HmacSHA256(timestamp+"\n"+secret, secret)。"""
    string_to_sign = f"{timestamp_s}\n{secret}"
    digest = hmac.new(secret.encode(), string_to_sign.encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


# ---------------------------------------------------------------- 消息


def build_text(ctx: dict[str, Any]) -> str:
    """构造纯文本通知内容（脱敏：不含 token/cookie）。"""
    plan = ctx.get("plan_name") or "（未绑定计划）"
    status = ctx.get("status") or ""
    status_cn = {
        "passed": "通过",
        "partial": "部分失败",
        "failed": "失败",
        "cancelled": "已取消",
    }.get(status, status)
    total = int(ctx.get("total") or 0)
    passed = int(ctx.get("passed") or 0)
    failed = int(ctx.get("failed") or 0)
    lines = [
        "VoyanTest 测试批次完成",
        f"计划：{plan}",
        f"批次：#{ctx.get('batch_id')} {ctx.get('batch_name') or ''}".rstrip(),
        f"结果：{status_cn}（{passed}/{total} 通过，{failed} 失败）",
    ]
    kinds = ctx.get("kinds") or {}
    if kinds:
        label = {"env": "环境", "auth": "鉴权", "data": "数据", "assertion": "断言",
                 "locator": "定位", "script": "脚本", "unknown": "未知"}
        parts = [f"{label.get(k, k)} {v}" for k, v in kinds.items() if v]
        if parts:
            lines.append("失败分类：" + " / ".join(parts))
    if ctx.get("real_defects"):
        lines.append(f"疑似真实缺陷：{ctx['real_defects']} 条")
    if ctx.get("retry_batch_id"):
        lines.append(f"已自动重试：批次 #{ctx['retry_batch_id']}")
    if ctx.get("self_heal_retry_batch_id"):
        lines.append(f"定位自愈重跑：批次 #{ctx['self_heal_retry_batch_id']}")
    if ctx.get("base_url"):
        lines.append(f"报告：{ctx['base_url']}/reports?batch_id={ctx.get('batch_id')}")
    return "\n".join(lines)


def build_payload(sub: Any, ctx: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """返回 (实际请求 URL, JSON body)。"""
    channel = str(getattr(sub, "channel", "custom") or "custom")
    secret = str(getattr(sub, "secret", "") or "")
    url = str(getattr(sub, "url", "") or "")
    text = build_text(ctx)
    at_mobiles = [str(x) for x in (getattr(sub, "at_mobiles", None) or []) if str(x).strip()]
    now_ms = int(time.time() * 1000)
    if channel == "dingtalk":
        real_url = url
        if secret:
            real_url += ("&" if "?" in real_url else "?") + f"timestamp={now_ms}&sign={sign_dingtalk(secret, now_ms)}"
        body: dict[str, Any] = {"msgtype": "text", "text": {"content": text}}
        if at_mobiles:
            body["at"] = {"atMobiles": at_mobiles}
        return real_url, body
    if channel == "wecom":
        body = {"msgtype": "text", "text": {"content": text}}
        if at_mobiles:
            body["text"]["mentioned_mobile_list"] = at_mobiles
        return url, body
    if channel == "feishu":
        body = {"msg_type": "text", "content": {"text": text}}
        if secret:
            now_s = int(time.time())
            body["timestamp"] = str(now_s)
            body["sign"] = sign_feishu(secret, now_s)
        return url, body
    # custom：POST JSON，保留原始字段方便自建网关渲染
    return url, {
        "event": ctx.get("event") or "batch_finished",
        "text": text,
        "batch_id": ctx.get("batch_id"),
        "plan_id": ctx.get("plan_id"),
        "plan_name": ctx.get("plan_name"),
        "status": ctx.get("status"),
        "passed": ctx.get("passed"),
        "failed": ctx.get("failed"),
    }


def sub_dict(sub: Any) -> dict[str, Any]:
    return {
        "id": sub.id,
        "project_id": sub.project_id,
        "plan_id": sub.plan_id,
        "name": sub.name,
        "channel": sub.channel,
        "url": sub.url,
        "has_secret": bool(sub.secret),
        "notify_on": sub.notify_on or DEFAULT_NOTIFY_ON,
        "at_mobiles": sub.at_mobiles or [],
        "enabled": bool(sub.enabled),
        "last_status": sub.last_status,
        "last_error": sub.last_error,
        "last_sent_at": sub.last_sent_at.isoformat() if sub.last_sent_at else None,
        "created_at": sub.created_at.isoformat() if sub.created_at else None,
    }


# ---------------------------------------------------------------- 发送


async def send_webhook(
    sub: Any,
    ctx: dict[str, Any],
    *,
    timeout: float = 5.0,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """发送单个 webhook，返回 {ok,status,error}，不抛异常。"""
    try:
        url, body = build_payload(sub, ctx)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": None, "error": f"构造失败: {exc}"}
    try:
        if client is None:
            async with httpx.AsyncClient(timeout=timeout) as cli:
                resp = await cli.post(url, json=body)
        else:
            resp = await client.post(url, json=body, timeout=timeout)
        ok = 200 <= resp.status_code < 300
        text = ""
        if not ok:
            text = str(resp.text)[:500]
        return {"ok": ok, "status": resp.status_code, "error": None if ok else text}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": None, "error": str(exc)[:500]}


async def _resolve_plan_id(db: Any, batch: Any) -> int | None:
    """解析批次所属测试计划：test_cycle 来源或父批次链。"""
    from app.models.test_cycle import TestCycle

    current = batch
    for _ in range(5):
        if current is None:
            return None
        if str(getattr(current, "source", "") or "") == "test_cycle" and getattr(current, "source_id", None):
            cycle = await db.get(TestCycle, int(current.source_id))
            if cycle is not None:
                return int(cycle.plan_id) if cycle.plan_id else None
        parent_id = getattr(current, "parent_batch_id", None)
        if not parent_id:
            return None
        from app import db_models

        current = await db.get(db_models.RunBatch, int(parent_id))
    return None


async def dispatch_batch_webhooks(
    db: Any,
    batch: Any,
    *,
    base_url: str = "",
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """批次完成时按项目/计划分派。失败只记录，不抛异常。"""
    from app.models.test_plan import TestPlan
    from app.models.webhook import WebhookSubscription

    plan_id = await _resolve_plan_id(db, batch)
    plan = await db.get(TestPlan, plan_id) if plan_id else None
    stmt = select(WebhookSubscription).where(
        WebhookSubscription.project_id == int(batch.project_id),
        WebhookSubscription.enabled.is_(True),
    )
    rows = (await db.execute(stmt)).scalars().all()
    matched = [r for r in rows if r.plan_id is None or int(r.plan_id) == int(plan_id or -1)]
    matched = [
        r for r in matched
        if "batch_finished" in (r.notify_on or DEFAULT_NOTIFY_ON)
    ]
    summary = batch.failure_summary if isinstance(batch.failure_summary, dict) else {}
    ctx: dict[str, Any] = {
        "event": "batch_finished",
        "batch_id": int(batch.id),
        "batch_name": batch.name or "",
        "plan_id": plan_id,
        "plan_name": plan.name if plan else "",
        "status": batch.status,
        "total": batch.total_cases,
        "passed": batch.passed,
        "failed": batch.failed,
        "kinds": summary.get("kinds") or {},
        "real_defects": summary.get("real_defects"),
        "retry_batch_id": summary.get("retry", {}).get("batch_id") if isinstance(summary.get("retry"), dict) else None,
        "self_heal_retry_batch_id": (
            summary.get("self_heal", {}).get("retry_batch_id")
            if isinstance(summary.get("self_heal"), dict) else None
        ),
        "base_url": base_url.rstrip("/"),
    }
    results: list[dict[str, Any]] = []
    if matched:
        results = list(await asyncio.gather(*(send_webhook(r, ctx, client=client) for r in matched)))
        from app.tz import now as tz_now

        now = tz_now()
        for row, res in zip(matched, results):
            row.last_status = "ok" if res.get("ok") else "failed"
            row.last_error = None if res.get("ok") else str(res.get("error") or "")[:2000]
            row.last_sent_at = now
        try:
            await db.commit()
        except Exception:  # noqa: BLE001
            logger.warning("webhook 状态写回失败", exc_info=True)
    return {"plan_id": plan_id, "matched": len(matched), "results": results, "context": ctx}


__all__ = [
    "CHANNELS", "DEFAULT_NOTIFY_ON", "NOTIFY_EVENTS",
    "sign_dingtalk", "sign_feishu", "build_text", "build_payload",
    "send_webhook", "dispatch_batch_webhooks", "sub_dict",
]
