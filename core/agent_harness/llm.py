"""092 Agent Harness Model Gateway。

OpenAI 兼容 function calling；当模型不支持 tools 时降级为 JSON 指令模式。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_JSON_RE = re.compile(r"\{.*\}", re.DOTALL)


class ModelError(RuntimeError):
    pass


def parse_tool_arguments(raw: str, tool_name: str = "") -> dict:
    """097：健壮解析 function arguments。

    部分 OpenAI 兼容模型会把 arguments 返回成带真实换行的字符串、二次编码字符串，
    或把整个 JSON 再包一层字符串；这里逐级解包，finish 还能从坏 JSON 中兜底提取。
    """
    text = (raw or "").strip()
    if not text:
        return {}
    value: Any = None
    for candidate in (text, text[text.find("{") : text.rfind("}") + 1] if "{" in text and "}" in text else ""):
        if not candidate:
            continue
        for strict in (False, True):
            try:
                value = json.loads(candidate, strict=strict)
                break
            except (json.JSONDecodeError, ValueError):
                value = None
        if value is not None:
            break
    # 二次编码：json.loads 结果仍是 JSON 字符串
    for _ in range(2):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (json.JSONDecodeError, ValueError):
                value = None
                break
    if isinstance(value, dict):
        return value
    if tool_name == "finish":
        status_m = re.search(r'"status"\s*:\s*"([^"]+)"', text)
        summary_m = re.search(r'"summary"\s*:\s*"((?:\\.|[^"\\])*)"', text, re.DOTALL)
        summary = ""
        if summary_m:
            try:
                summary = json.loads(f'"{summary_m.group(1)}"')
            except (json.JSONDecodeError, ValueError):
                summary = summary_m.group(1).replace("\\n", "\n").replace('\\"', '"')
        if status_m or summary_m:
            return {"status": status_m.group(1) if status_m else "completed", "summary": summary}
    return {"_raw": text}


def _parse_json_action(text: str) -> dict | None:
    """从纯文本中解析 JSON 动作（降级模式）。"""
    if not text:
        return None
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = candidate.strip("`")
        if candidate.startswith("json"):
            candidate = candidate[4:]
    match = _JSON_RE.search(candidate)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    return data


class ModelGateway:
    def __init__(
        self,
        *,
        client=None,
        model: str | None = None,
        agent_type: str = "generation",
        timeout_s: float = 120.0,
    ):
        self._client = client
        self._model = model
        self._agent_type = agent_type
        self._timeout_s = timeout_s
        self._tools_supported = True

    async def _ensure_client(self):
        if self._client is not None and self._model:
            return
        from core.llm_wrapper import _resolve_config, create_openai_client

        key, base, model = await _resolve_config(agent_type=self._agent_type)
        if not key:
            raise ModelError("未配置可用的 LLM API Key")
        # 复用平台统一客户端工厂：opencode zen 网关需要 x-opencode-session 头
        self._client = await create_openai_client(
            api_key=key, api_base=base or None, agent_type=self._agent_type
        )
        self._model = self._model or model
        if not self._model:
            raise ModelError("未配置 LLM 模型")

    @property
    def model(self) -> str | None:
        return self._model

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.2,
        max_tokens: int = 2000,
    ) -> dict[str, Any]:
        """调用模型，返回 content / tool_calls / usage。"""
        await self._ensure_client()
        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        use_tools = bool(tools) and self._tools_supported
        if use_tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        async def _create(create_kwargs: dict[str, Any]):
            # 网络抖动/网关 5xx/限流：最多重试 2 次（1s、2s 退避）
            for attempt in range(3):
                try:
                    return await self._client.chat.completions.create(**create_kwargs)
                except Exception as exc:  # noqa: BLE001
                    status = getattr(exc, "status_code", None)
                    retryable = status is None or status == 429 or (isinstance(status, int) and status >= 500)
                    if attempt < 2 and retryable:
                        logger.warning("模型调用失败，%.0fs 后重试（第 %d 次）: %s", attempt + 1, attempt + 1, exc)
                        await asyncio.sleep(1.0 * (attempt + 1))
                        continue
                    raise

        try:
            resp = await _create(kwargs)
        except Exception as exc:  # noqa: BLE001
            status = getattr(exc, "status_code", None)
            if use_tools and status in (400, 422):
                logger.warning("模型不支持 tools，降级 JSON 模式: %s", exc)
                self._tools_supported = False
                retry_messages = list(messages)
                retry_messages.append(
                    {
                        "role": "system",
                        "content": (
                            "本模型不支持工具调用协议。请用 JSON 回复："
                            '{"thought":"...","tool":"工具名","arguments":{...}}；'
                            '完成任务时用 {"thought":"...","tool":"finish","arguments":{"status":"completed","summary":"..."}}'
                        ),
                    }
                )
                resp = await _create(
                    {
                        "model": self._model,
                        "messages": retry_messages,
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                    }
                )
            else:
                raise ModelError(f"模型调用失败: {exc}") from exc

        choice = resp.choices[0].message
        content = (choice.content or "").strip()
        tool_calls: list[dict[str, Any]] = []
        for tc in getattr(choice, "tool_calls", None) or []:
            args = parse_tool_arguments(tc.function.arguments or "{}", tc.function.name or "")
            tool_calls.append(
                {"id": tc.id, "name": tc.function.name, "arguments": args if isinstance(args, dict) else {}}
            )
        # 降级 JSON 模式：从 content 解析动作
        if not use_tools or (not tool_calls and content):
            parsed = _parse_json_action(content)
            if parsed and ("tool" in parsed or "action" in parsed):
                name = str(parsed.get("tool") or parsed.get("action") or "").strip()
                args = parsed.get("arguments") or parsed.get("args") or {}
                thought = str(parsed.get("thought") or parsed.get("plan") or "").strip()
                content = thought or content
                if name:
                    tool_calls.append({"id": f"json-{len(tool_calls)+1}", "name": name, "arguments": args if isinstance(args, dict) else {}})
        usage_raw = getattr(resp, "usage", None)
        usage = {
            "prompt_tokens": getattr(usage_raw, "prompt_tokens", 0) or 0,
            "completion_tokens": getattr(usage_raw, "completion_tokens", 0) or 0,
            "total_tokens": getattr(usage_raw, "total_tokens", 0) or 0,
        }
        return {"content": content, "tool_calls": tool_calls, "usage": usage, "model": self._model}
