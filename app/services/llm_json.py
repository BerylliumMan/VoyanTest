"""066 统一 LLM JSON 调用：超时、一次修复重试、失败降级。"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from app.config import get_settings

logger = logging.getLogger(__name__)


class LLMUnavailable(RuntimeError):
    pass


def _parse(text: str) -> Any:
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:].lstrip()
    start_obj, end_obj = raw.find("{"), raw.rfind("}")
    start_arr, end_arr = raw.find("["), raw.rfind("]")
    candidates = []
    if start_obj >= 0 and end_obj > start_obj:
        candidates.append(raw[start_obj:end_obj + 1])
    if start_arr >= 0 and end_arr > start_arr:
        candidates.append(raw[start_arr:end_arr + 1])
    for candidate in sorted(candidates, key=len, reverse=True):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    raise ValueError("no json object/array")


async def call_json(
    system: str,
    payload: Any,
    *,
    agent_type: str = "generation",
    timeout_s: int | None = None,
    max_chars: int | None = None,
    retries: int = 1,
) -> Any:
    """调用模型并返回解析后的 JSON；失败抛 LLMUnavailable。"""
    settings = get_settings()
    if not getattr(settings, "llm_enhance_enabled", True):
        raise LLMUnavailable("llm_enhance_disabled")
    from app.gen.model_client import call_model

    if not isinstance(payload, str):
        payload = json.dumps(payload, ensure_ascii=False, default=str)
    payload = payload[: max_chars or settings.llm_enhance_max_input_chars]
    timeout = timeout_s or settings.llm_enhance_timeout_s
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": payload},
    ]
    last_error = ""
    for attempt in range(retries + 1):
        try:
            text = await asyncio.wait_for(
                call_model(messages, temperature=0.1, agent_type=agent_type),
                timeout=timeout,
            )
            if not isinstance(text, str):
                text = getattr(text, "content", "") or ""
            return _parse(text)
        except asyncio.TimeoutError as exc:
            last_error = f"timeout {timeout}s"
            logger.warning("LLM JSON 调用超时（attempt %s）", attempt + 1)
            if attempt >= retries:
                raise LLMUnavailable(last_error) from exc
        except LLMUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一降级
            last_error = str(exc)
            logger.warning("LLM JSON 解析/调用失败（attempt %s）：%s", attempt + 1, exc)
            if attempt >= retries:
                raise LLMUnavailable(last_error) from exc
        messages.append({
            "role": "user",
            "content": "上一次输出不是合法 JSON。只输出一个合法 JSON（对象或数组），不要 markdown、不要解释。",
        })
    raise LLMUnavailable(last_error or "llm_unavailable")
