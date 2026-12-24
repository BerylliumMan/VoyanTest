"""098 原生平台工具：25 个工具定义 + 写审批 mixin。

- 读工具：由 `ToolBus` 的 `_{name}` / 去 `platform_` 前缀 handler 直接执行。
- 写工具：`risk_of(name) != "read"`；`ToolBus.execute()` 只做预演
  （`prepare_write`，不得写库）；loop 审批前调用 `approval_preview` 生成
  risk/before/after/预览摘要；用户批准后调用 `execute_approved()` →
  `apply_write()` 真正落库并记 `harness_changes` + 审计。
"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import HTTPException

from core.agent_harness.tool_risks import risk_of

logger = logging.getLogger(__name__)


def _fn(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
            },
        },
    }


_INT = {"type": "integer"}
_STR = {"type": "string"}
_BOOL = {"type": "boolean"}


NATIVE_TOOL_DEFINITIONS: list[dict] = [
    # ── 用例域 ──────────────────────────────────────────────
    _fn(
        "platform_case_health",
        "检查项目用例资产健康度（步骤/断言/定位/缺字段等）；只读。不传 project_id 时使用会话项目。",
        {
            "project_id": {"type": "integer", "description": "项目 ID；缺省取会话项目"},
        },
    ),
    _fn(
        "platform_suggest_case_assertions",
        "为一个用例生成断言补充建议（确定性规则，不调用大模型）；只读。",
        {"case_id": {"type": "integer", "description": "用例 ID"}},
        ["case_id"],
    ),
    _fn(
        "platform_case_create",
        "新建测试用例（UI/功能/接口）。只读预演；必须经审批后才会落库。",
        {
            "project_id": {"type": "integer", "description": "项目 ID；缺省取会话项目"},
            "name": {"type": "string", "description": "用例名称"},
            "case_kind": {"type": "string", "description": "用例类型：functional / api / ui 等，缺省 functional"},
            "module_id": {"type": "integer", "description": "可选模块 ID"},
            "description": {"type": "string", "description": "用例描述/前置条件"},
            "steps": {
                "type": "array",
                "description": "步骤列表：action/target/value/expected/selector 等字段",
                "items": {"type": "object"},
            },
            "api_spec": {"type": "object", "description": "接口用例的 api_spec 快照（case_kind=api 时可传）"},
        },
        ["name"],
    ),
    _fn(
        "platform_case_update",
        "修改已有用例的名称/描述/步骤/模块。只读预演；必须经审批后才会落库。",
        {
            "case_id": {"type": "integer", "description": "用例 ID"},
            "name": {"type": "string", "description": "新名称"},
            "description": {"type": "string", "description": "新描述"},
            "module_id": {"type": "integer", "description": "新模块 ID"},
            "case_kind": {"type": "string", "description": "新用例类型"},
            "steps": {
                "type": "array",
                "description": "替换后的完整步骤列表",
                "items": {"type": "object"},
            },
        },
        ["case_id"],
    ),
    _fn(
        "platform_case_delete",
        "删除用例（高风险、不可恢复）。只读预演；必须经审批后才会执行。",
        {"case_id": {"type": "integer", "description": "要删除的用例 ID"}},
        ["case_id"],
    ),
    # ── 执行域 ──────────────────────────────────────────────
    _fn(
        "platform_execution_plan",
        "根据参数或会话选中用例生成执行计划预览（批次/浏览器/并发/分片/环境），不启动批次、不写库。",
        {
            "case_ids": {"type": "array", "items": {"type": "integer"}, "description": "待执行用例 ID；缺省取会话选中项"},
            "environment_id": {"type": "integer", "description": "环境 ID"},
            "agent_id": {"type": "integer", "description": "指定客户端节点 ID（可选）"},
            "concurrency": {"type": "integer", "description": "API 并发 1–32"},
            "browser": {"type": "string", "description": "chromium / firefox / webkit"},
            "shard_agents": {"type": "array", "items": {"type": "string"}, "description": "分片客户端名称"},
            "shard_count": {"type": "integer", "description": "分片数量"},
            "auto_retry": {"type": "boolean", "description": "是否启用环境失败自动重试（049）"},
            "note": {"type": "string", "description": "备注/依据"},
        },
    ),
    _fn(
        "platform_list_batches",
        "列出项目最近的执行批次（含状态与失败摘要）；只读。",
        {
            "project_id": {"type": "integer", "description": "项目 ID；缺省取会话项目"},
            "status": {"type": "string", "description": "按批次状态过滤：running/passed/partial/failed/cancelled"},
            "limit": {"type": "integer", "description": "返回条数，默认 10，最大 50"},
        },
    ),
    _fn(
        "platform_resource_status",
        "查看执行资源（在线客户端/Worker/并发占用/队列）；只读。",
        {"project_id": {"type": "integer", "description": "项目 ID；缺省取会话项目"}},
    ),
    _fn(
        "platform_execution_start",
        "按计划启动一批用例执行（创建批次并运行）。高风险写操作；必须经审批后才会启动。",
        {
            "case_ids": {"type": "array", "items": {"type": "integer"}, "description": "待执行用例 ID"},
            "environment_id": {"type": "integer", "description": "环境 ID"},
            "agent_id": {"type": "integer", "description": "指定客户端节点 ID"},
            "concurrency": {"type": "integer", "description": "API 并发 1–32"},
            "browser": {"type": "string", "description": "chromium / firefox / webkit"},
            "auto_retry": {"type": "boolean", "description": "是否启用环境失败自动重试"},
            "plan": {"type": "object", "description": "可选：platform_execution_plan 返回的计划摘要"},
        },
        ["case_ids"],
    ),
    _fn(
        "platform_execution_stop",
        "停止正在运行的批次（保留已产生结果）。高风险；必须经审批后才会执行。",
        {"batch_id": {"type": "integer", "description": "批次 ID"}},
        ["batch_id"],
    ),
    _fn(
        "platform_retry_failed",
        "对批次中的失败用例创建失败重跑批次。写操作；必须经审批后才会执行。",
        {
            "batch_id": {"type": "integer", "description": "源批次 ID"},
            "kinds": {"type": "array", "items": {"type": "string"}, "description": "只重跑指定失败分类"},
            "max_cases": {"type": "integer", "description": "最多重跑用例数，默认 20"},
        },
        ["batch_id"],
    ),
    # ── 报告域 ──────────────────────────────────────────────
    _fn(
        "platform_list_reports",
        "列出项目最近的执行报告/批次摘要（含通过率与失败分布）；只读。",
        {
            "project_id": {"type": "integer", "description": "项目 ID；缺省取会话项目"},
            "kind": {"type": "string", "description": "执行类型，如 batch/api/ui/mixed"},
            "status": {"type": "string", "description": "批次状态过滤"},
            "limit": {"type": "integer", "description": "返回条数，默认 10，最大 50"},
        },
    ),
    _fn(
        "platform_report_detail",
        "读取某批次的完整报告摘要：失败分类、失败用例与失败原因、证据引用；只读。",
        {"batch_id": {"type": "integer", "description": "批次 ID"}},
        ["batch_id"],
    ),
    _fn(
        "platform_report_analyze",
        "对批次报告做 AI 分析（失败归因、风险与建议），结果带缓存；只读，不会修改业务数据。",
        {
            "batch_id": {"type": "integer", "description": "批次 ID"},
            "focus": {"type": "string", "description": "可选：分析重点，如某失败分类或某用例"},
            "refresh": {"type": "boolean", "description": "是否强制刷新缓存分析"},
        },
        ["batch_id"],
    ),
    _fn(
        "platform_report_to_case",
        "把批次报告中的失败场景沉淀为新的回归测试用例。写操作；必须经审批后才会落库。",
        {
            "batch_id": {"type": "integer", "description": "报告批次 ID"},
            "run_id": {"type": "integer", "description": "失败运行 ID；缺省取该批首个失败 run"},
            "name": {"type": "string", "description": "新用例名称"},
            "description": {"type": "string", "description": "新用例描述/复现步骤"},
        },
        ["batch_id"],
    ),
    _fn(
        "platform_report_to_defect",
        "把批次报告中的失败转为质量缺陷报告（复用现有缺陷体系）。写操作；必须经审批后才会创建。",
        {
            "batch_id": {"type": "integer", "description": "报告批次 ID"},
            "run_id": {"type": "integer", "description": "失败运行 ID；缺省取该批首个失败 run"},
            "title": {"type": "string", "description": "缺陷标题（可选）"},
        },
        ["batch_id"],
    ),
    _fn(
        "platform_share_report",
        "为批次报告生成只读分享链接（含 HTML 与 PDF）。写操作；必须经审批后才会生成/返回 token。",
        {"batch_id": {"type": "integer", "description": "批次 ID"}},
        ["batch_id"],
    ),
    # ── 设置域（仅 platform-admin + admin 会话）────────────────
    _fn(
        "platform_settings_overview",
        "查看 Harness/平台设置概览（模型、Profile、Worker、功能开关）；只读。",
        {},
    ),
    _fn(
        "platform_settings_check",
        "体检当前系统设置（模型连通性、默认 Profile、密钥占位、Worker/队列等）并给出问题清单；只读。",
        {},
    ),
    _fn(
        "platform_settings_update_ai",
        "更新全局 AI 模型配置（model/api_base/temperature/max_context_tokens/enable_thinking/api_key）。"
        "写操作，需审批；api_key 只写不回显，传 *** 或省略表示不修改。",
        {
            "model": {"type": "string", "description": "模型名"},
            "api_base": {"type": "string", "description": "OpenAI 兼容 API Base"},
            "temperature": {"type": "number", "description": "采样温度 0–2"},
            "max_context_tokens": {"type": "integer", "description": "上下文窗口"},
            "enable_thinking": {"type": "boolean", "description": "是否启用思考"},
            "api_key": {"type": "string", "description": "新 API Key（只写）；省略或 *** 保持不变"},
        },
    ),
    _fn(
        "platform_profile_list",
        "列出 Harness Agent Profile（工具白名单、审批工具、提示词等）；只读。",
        {},
    ),
    _fn(
        "platform_profile_update",
        "更新某个 Agent Profile（工具白名单/审批工具/提示词/轮次限制等）。写操作；必须经审批后才会落库。",
        {
            "profile_id": {"type": "integer", "description": "Profile ID"},
            "tool_allowlist": {"type": "array", "items": {"type": "string"}, "description": "工具白名单"},
            "approval_tools": {"type": "array", "items": {"type": "string"}, "description": "额外需审批的工具"},
            "system_prompt": {"type": "string", "description": "系统提示词"},
            "max_turns": {"type": "integer", "description": "最大轮次"},
            "max_tool_calls": {"type": "integer", "description": "最大工具调用数"},
            "timeout_s": {"type": "integer", "description": "单会话超时秒数"},
        },
        ["profile_id"],
    ),
    _fn(
        "platform_model_test",
        "测试当前或指定模型配置是否可用（发送最小请求）；只读，不修改配置、不打印密钥。",
        {
            "model": {"type": "string", "description": "可选：覆盖模型名"},
            "api_base": {"type": "string", "description": "可选：覆盖 API Base"},
            "api_key": {"type": "string", "description": "可选：覆盖 API Key（只写）"},
            "prompt": {"type": "string", "description": "测试提示词，缺省 ping"},
        },
    ),
    _fn(
        "platform_worker_status",
        "查看执行 Worker/队列/客户端节点运行状态；只读。",
        {},
    ),
    # ── 知识域 ──────────────────────────────────────────────
    _fn(
        "knowledge_add",
        "写入一条项目知识（测试经验、环境约束、定位技巧等），供后续会话检索。写操作；必须经审批后才会落库。",
        {
            "title": {"type": "string", "description": "知识标题"},
            "content": {"type": "string", "description": "知识内容（Markdown 或纯文本，≤8KB）"},
            "tags": {"type": "array", "items": {"type": "string"}, "description": "标签"},
            "project_id": {"type": "integer", "description": "项目 ID；缺省取会话项目"},
            "source_session_id": {"type": "string", "description": "来源会话 ID（可选）"},
            "source_case_id": {"type": "integer", "description": "来源用例 ID（可选）"},
        },
        ["title", "content"],
    ),
]

NATIVE_TOOL_NAMES: tuple[str, ...] = tuple(d["function"]["name"] for d in NATIVE_TOOL_DEFINITIONS)


class NativeToolMixin:
    """写工具“预演 → 审批 → 执行”协议与原生 handler 分派。

    `ToolBus` 继承本 mixin；handler 命名约定：
    - 读工具：`_{name}` 或去掉 `platform_` 前缀的 `_{x}`（与旧工具一致）
    - 写工具：`_prepare_{name}`（只读预演）+ `_apply_{name}`（审批后落库）
    """

    async def _run_native(self, name: str, handler: Any, args: dict | None, *, measure: bool = True) -> dict:
        started = time.monotonic()
        try:
            result = await handler(args or {})
        except HTTPException as exc:
            detail = exc.detail
            if not isinstance(detail, str):
                detail = str(detail)
            result = {
                "ok": False,
                "summary": (detail or f"工具 {name} 执行失败")[:500],
                "data": {"status_code": exc.status_code},
            }
        except Exception as exc:  # noqa: BLE001
            logger.exception("Agent 原生工具执行异常: %s", name)
            result = {"ok": False, "summary": f"工具异常: {exc}"}
        if not isinstance(result, dict):
            result = {"ok": False, "summary": f"工具 {name} 返回格式异常"}
        result.setdefault("ok", False)
        if measure:
            result["duration_ms"] = int((time.monotonic() - started) * 1000)
        return result

    # ── 098 用例资产域 handlers ─────────────────────────────
    @asynccontextmanager
    async def _asset_session(self):
        """为原生工具打开独立 DB 会话并载入当前会话用户。"""
        from app.database import AsyncSessionLocal
        from app.db_models import User

        async with AsyncSessionLocal() as db:
            user = await db.get(User, self.user_id) if self.user_id else None
            yield db, user

    @staticmethod
    def _asset_project_id(args: dict, default: int | None) -> int | None:
        raw = args.get("project_id")
        if raw is None or raw == "":
            raw = default
        if raw is None or raw == "":
            return None
        try:
            return int(raw)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="project_id 必须是整数") from None

    async def _case_health(self, args: dict) -> dict:
        from app.services.harness_assets import case_health

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法检查用例资产"}
        project_id = self._asset_project_id(args or {}, self.project_id)
        if project_id is None:
            return {"ok": False, "summary": "project_id 不能为空（或会话未绑定项目）"}
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            data = await case_health(db, project_id, user=user)
        return {
            "ok": True,
            "summary": (
                f"用例资产：共 {data['total']} 条（UI {data['by_kind']['ui']} / 接口 {data['by_kind']['api']} / "
                f"功能 {data['by_kind']['functional']}）；缺断言 {data['cases_without_assertions']} 条，"
                f"近 7 天失败 {data['recently_failing']} 次"
            ),
            "data": data,
        }

    async def _suggest_case_assertions(self, args: dict) -> dict:
        from app.services.harness_assets import suggest_case_assertions

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法生成断言建议"}
        case_id = (args or {}).get("case_id")
        if case_id is None or case_id == "":
            return {"ok": False, "summary": "case_id 不能为空"}
        try:
            case_id = int(case_id)
        except (TypeError, ValueError):
            return {"ok": False, "summary": "case_id 必须是整数"}
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            data = await suggest_case_assertions(db, user, case_id)
        suggestions = data.get("suggestions") or []
        return {
            "ok": True,
            "summary": (
                f"为用例 {case_id} 生成 {len(suggestions)} 条断言建议（仅建议，未写入）"
                if suggestions
                else f"用例 {case_id} 的步骤均已有断言，无需补充"
            ),
            "data": data,
        }

    async def _case_create_impl(self, args: dict, *, dry_run: bool) -> dict:
        from app.services.harness_assets import create_case_from_args

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法创建用例"}
        project_id = self._asset_project_id(args, self.project_id)
        if project_id is None:
            return {"ok": False, "summary": "project_id 不能为空（或会话未绑定项目）"}
        name = str(args.get("name") or "").strip()
        if not name:
            return {"ok": False, "summary": "用例名称 name 不能为空"}
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            return await create_case_from_args(
                db,
                user,
                project_id=project_id,
                name=name,
                description=args.get("description"),
                case_kind=str(args.get("case_kind") or "functional"),
                steps=args.get("steps"),
                api_spec=args.get("api_spec"),
                module_id=args.get("module_id"),
                tags=args.get("tags"),
                priority=args.get("priority"),
                session_id=self.session_id,
                dry_run=dry_run,
            )

    async def _prepare_platform_case_create(self, args: dict) -> dict:
        return await self._case_create_impl(args or {}, dry_run=True)

    async def _apply_platform_case_create(self, args: dict) -> dict:
        return await self._case_create_impl(args or {}, dry_run=False)

    async def _case_update_impl(self, args: dict, *, dry_run: bool) -> dict:
        from app.services.harness_assets import update_case_from_args

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法更新用例"}
        raw_id = args.get("case_id")
        if raw_id is None or raw_id == "":
            return {"ok": False, "summary": "case_id 不能为空"}
        try:
            case_id = int(raw_id)
        except (TypeError, ValueError):
            return {"ok": False, "summary": "case_id 必须是整数"}
        patch = {k: v for k, v in (args or {}).items() if k != "case_id"}
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            return await update_case_from_args(
                db,
                user,
                case_id,
                patch=patch,
                session_id=self.session_id,
                dry_run=dry_run,
            )

    async def _prepare_platform_case_update(self, args: dict) -> dict:
        return await self._case_update_impl(args or {}, dry_run=True)

    async def _apply_platform_case_update(self, args: dict) -> dict:
        return await self._case_update_impl(args or {}, dry_run=False)

    async def _case_delete_impl(self, args: dict, *, dry_run: bool) -> dict:
        from app.services.harness_assets import delete_case

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法删除用例"}
        raw_id = args.get("case_id")
        if raw_id is None or raw_id == "":
            return {"ok": False, "summary": "case_id 不能为空"}
        try:
            case_id = int(raw_id)
        except (TypeError, ValueError):
            return {"ok": False, "summary": "case_id 必须是整数"}
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            return await delete_case(db, user, case_id, session_id=self.session_id, dry_run=dry_run)

    async def _prepare_platform_case_delete(self, args: dict) -> dict:
        return await self._case_delete_impl(args or {}, dry_run=True)

    async def _apply_platform_case_delete(self, args: dict) -> dict:
        return await self._case_delete_impl(args or {}, dry_run=False)

    # ── 098 执行中心 handlers ──────────────────────────────
    _EXEC_FIELDS = (
        "case_ids", "environment_id", "concurrency", "shard_agents", "shard_count",
        "agent_names", "browser", "session_reuse", "stop_on_error", "auto_retry",
        "environment_name",
    )

    @classmethod
    def _execution_fields(cls, args: dict) -> dict:
        args = args or {}
        fields: dict[str, Any] = {}
        plan = args.get("plan")
        if isinstance(plan, dict):
            for key in cls._EXEC_FIELDS:
                if key in plan:
                    fields[key] = plan.get(key)
        for key in cls._EXEC_FIELDS:
            if key in args and args.get(key) is not None:
                fields[key] = args.get(key)
        return fields

    def _execution_project_id(self, args: dict) -> int | None:
        args = args or {}
        raw = args.get("project_id")
        if raw is None and isinstance(args.get("plan"), dict):
            raw = args["plan"].get("project_id")
        if raw is None or raw == "":
            raw = self.project_id
        if raw is None or raw == "":
            return None
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None

    async def _execution_plan(self, args: dict) -> dict:
        from app.services.harness_execution import build_execution_plan

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法生成执行计划"}
        project_id = self._execution_project_id(args or {})
        if project_id is None:
            return {"ok": False, "summary": "project_id 不能为空（或会话未绑定项目）"}
        fields = self._execution_fields(args or {})
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            plan = await build_execution_plan(db, user, project_id, **fields)
        return {"ok": bool(plan.get("ok")), "summary": plan.get("summary", ""), "data": plan}

    async def _list_batches(self, args: dict) -> dict:
        from app.services.harness_execution import list_batches

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法列出批次"}
        args = args or {}
        project_id = self._asset_project_id(args, self.project_id)
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            return await list_batches(
                db,
                user,
                project_id=project_id,
                status=args.get("status"),
                page=args.get("page") or 1,
                size=args.get("limit") or args.get("size") or 20,
            )

    async def _resource_status(self, args: dict) -> dict:
        from app.services.harness_execution import resource_status

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法读取资源状态"}
        project_id = self._asset_project_id(args or {}, self.project_id)
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            return await resource_status(db, user, project_id=project_id)

    async def _prepare_platform_execution_start(self, args: dict) -> dict:
        from app.services.harness_execution import build_execution_plan

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法启动执行"}
        project_id = self._execution_project_id(args or {})
        if project_id is None:
            return {"ok": False, "summary": "project_id 不能为空（或会话未绑定项目）"}
        fields = self._execution_fields(args or {})
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            plan = await build_execution_plan(db, user, project_id, **fields)
        if not plan.get("ok"):
            return {"ok": False, "summary": plan.get("summary", "执行计划无效"), "data": plan}
        preview = {
            "cases": [
                {"id": c["id"], "name": c["name"], "case_kind": c["case_kind"]}
                for c in plan.get("cases") or []
            ],
            "environment_id": plan.get("environment_id"),
            "environment_name": plan.get("environment_name"),
            "concurrency": plan.get("concurrency"),
            "case_count": len(plan.get("cases") or []),
            "risks": plan.get("risks") or [],
            "estimated_seconds": plan.get("estimated_seconds"),
            "browser": plan.get("browser"),
        }
        return {
            "ok": True,
            "summary": "预演启动执行：" + str(plan.get("summary") or ""),
            "data": {
                **plan,
                "preview": preview,
                "changes": [
                    {
                        "action": "start",
                        "case_ids": plan.get("case_ids") or [],
                        "environment_id": plan.get("environment_id"),
                        "case_count": len(plan.get("cases") or []),
                    }
                ],
            },
        }

    async def _apply_platform_execution_start(self, args: dict) -> dict:
        from app.services.harness_execution import start_execution

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法启动执行"}
        project_id = self._execution_project_id(args or {})
        if project_id is None:
            return {"ok": False, "summary": "project_id 不能为空（或会话未绑定项目）"}
        fields = self._execution_fields(args or {})
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            return await start_execution(db, user, project_id, fields, session_id=self.session_id)

    async def _prepare_platform_execution_stop(self, args: dict) -> dict:
        from app.services.harness_execution import preview_stop_execution

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法停止执行"}
        raw_id = (args or {}).get("batch_id")
        if raw_id is None or raw_id == "":
            return {"ok": False, "summary": "batch_id 不能为空"}
        try:
            batch_id = int(raw_id)
        except (TypeError, ValueError):
            return {"ok": False, "summary": "batch_id 必须是整数"}
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            return await preview_stop_execution(db, user, batch_id)

    async def _apply_platform_execution_stop(self, args: dict) -> dict:
        from app.services.harness_execution import stop_execution

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法停止执行"}
        raw_id = (args or {}).get("batch_id")
        if raw_id is None or raw_id == "":
            return {"ok": False, "summary": "batch_id 不能为空"}
        try:
            batch_id = int(raw_id)
        except (TypeError, ValueError):
            return {"ok": False, "summary": "batch_id 必须是整数"}
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            return await stop_execution(db, user, batch_id, session_id=self.session_id)

    async def _prepare_platform_retry_failed(self, args: dict) -> dict:
        from app.services.harness_execution import preview_retry_failed_execution

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法重跑失败用例"}
        raw_id = (args or {}).get("batch_id")
        if raw_id is None or raw_id == "":
            return {"ok": False, "summary": "batch_id 不能为空"}
        try:
            batch_id = int(raw_id)
        except (TypeError, ValueError):
            return {"ok": False, "summary": "batch_id 必须是整数"}
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            return await preview_retry_failed_execution(db, user, batch_id)

    async def _apply_platform_retry_failed(self, args: dict) -> dict:
        from app.services.harness_execution import retry_failed_execution

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法重跑失败用例"}
        raw_id = (args or {}).get("batch_id")
        if raw_id is None or raw_id == "":
            return {"ok": False, "summary": "batch_id 不能为空"}
        try:
            batch_id = int(raw_id)
        except (TypeError, ValueError):
            return {"ok": False, "summary": "batch_id 必须是整数"}
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            return await retry_failed_execution(db, user, batch_id, session_id=self.session_id)

    # ── 098 报告域 handlers ────────────────────────────────
    @staticmethod
    def _report_batch_id(args: dict) -> int:
        raw = (args or {}).get("batch_id")
        if raw is None or raw == "":
            raise HTTPException(status_code=422, detail="batch_id 不能为空")
        try:
            return int(raw)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="batch_id 必须是整数") from None

    async def _list_reports(self, args: dict) -> dict:
        from app.services.harness_insights import report_list

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法列出报告"}
        args = args or {}
        project_id = self._asset_project_id(args, self.project_id)
        try:
            limit = int(args.get("limit") or args.get("size") or 10)
        except (TypeError, ValueError):
            limit = 10
        limit = max(1, min(limit, 50))
        try:
            page = max(1, int(args.get("page") or 1))
        except (TypeError, ValueError):
            page = 1
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            data = await report_list(
                db,
                user,
                project_id=project_id,
                page=page,
                size=limit,
                status=args.get("status") or None,
            )
        items = data.get("items") or []
        failed = sum(1 for item in items if item.get("status") in ("failed", "partial"))
        return {
            "ok": True,
            "summary": f"最近 {len(items)} 个批次（共 {data.get('total', len(items))} 个），其中失败/部分通过 {failed} 个",
            "data": data,
        }

    async def _report_detail(self, args: dict) -> dict:
        from app.services.harness_insights import report_detail

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法读取报告"}
        batch_id = self._report_batch_id(args or {})
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            data = await report_detail(db, user, batch_id)
        failed = len(data.get("failed_runs") or [])
        analysis = data.get("analysis") or {}
        return {
            "ok": True,
            "summary": (
                f"批次 #{batch_id} · {data.get('name') or ''}：共 {data.get('total_cases', 0)} 条，"
                f"通过 {data.get('passed', 0)} / 失败 {data.get('failed', 0)}；失败 run {failed} 条"
                + (f"；分析：{str(analysis.get('verdict') or '')[:80]}" if analysis.get("verdict") else "")
            ),
            "data": data,
        }

    async def _report_analyze(self, args: dict) -> dict:
        from app.services.harness_insights import (
            ANALYSIS_KIND,
            _get_cache,
            _row_fresh,
            analyse_batch,
        )

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法分析报告"}
        args = args or {}
        batch_id = self._report_batch_id(args)
        want_refresh = bool(args.get("refresh"))
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            force = want_refresh
            if not force:
                # 工具语义：缺失/过期缓存时主动生成一次；新鲜缓存直接复用
                from app.db_models import RunBatch

                batch = await db.get(RunBatch, batch_id)
                if batch is not None:
                    row = await _get_cache(
                        db,
                        project_id=int(batch.project_id or 0),
                        surface="reports",
                        entity_id=str(batch.id),
                        kind=ANALYSIS_KIND,
                    )
                    force = not (_row_fresh(row) and getattr(row, "source", None) == "llm")
                else:
                    force = True
            data = await analyse_batch(db, batch_id=batch_id, user=user, refresh=force)
        failed = len(data.get("failures") or [])
        return {
            "ok": True,
            "summary": f"批次 #{batch_id} 失败分析（来源 {data.get('source')}）：{str(data.get('verdict') or '')[:120]}；失败项 {failed} 条",
            "data": data,
        }

    async def _prepare_platform_report_to_case(self, args: dict) -> dict:
        from app.services.harness_insights import preview_report_to_case

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法生成用例预演"}
        args = args or {}
        batch_id = self._report_batch_id(args)
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            res = await preview_report_to_case(
                db,
                user,
                batch_id=batch_id,
                run_id=args.get("run_id"),
                name=args.get("name"),
                description=args.get("description"),
            )
            return {"ok": bool(res.get("ok")), "summary": res.get("summary") or "", "data": res}

    async def _apply_platform_report_to_case(self, args: dict) -> dict:
        from app.services.harness_insights import report_to_case

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法创建回归用例"}
        args = args or {}
        batch_id = self._report_batch_id(args)
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            res = await report_to_case(
                db,
                user,
                batch_id=batch_id,
                run_id=args.get("run_id"),
                name=args.get("name"),
                description=args.get("description"),
                session_id=self.session_id,
            )
            return {"ok": bool(res.get("ok")), "summary": res.get("summary") or "", "data": res}

    async def _prepare_platform_report_to_defect(self, args: dict) -> dict:
        from app.services.harness_insights import preview_report_to_defect

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法生成缺陷预演"}
        args = args or {}
        batch_id = self._report_batch_id(args)
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            res = await preview_report_to_defect(
                db,
                user,
                batch_id=batch_id,
                run_id=args.get("run_id"),
                title=args.get("title"),
            )
            return {"ok": bool(res.get("ok")), "summary": res.get("summary") or "", "data": res}

    async def _apply_platform_report_to_defect(self, args: dict) -> dict:
        from app.services.harness_insights import report_to_defect

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法生成缺陷报告"}
        args = args or {}
        batch_id = self._report_batch_id(args)
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            res = await report_to_defect(
                db,
                user,
                batch_id=batch_id,
                run_id=args.get("run_id"),
                title=args.get("title"),
                session_id=self.session_id,
            )
            return {"ok": bool(res.get("ok")), "summary": res.get("summary") or "", "data": res}

    async def _prepare_platform_share_report(self, args: dict) -> dict:
        from app.services.harness_insights import report_share_preview

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法预演分享"}
        args = args or {}
        batch_id = self._report_batch_id(args)
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            res = await report_share_preview(db, user, batch_id=batch_id)
            return {"ok": bool(res.get("ok")), "summary": res.get("summary") or "", "data": res}

    async def _apply_platform_share_report(self, args: dict) -> dict:
        from app.services.harness_insights import share_report

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法生成分享链接"}
        args = args or {}
        batch_id = self._report_batch_id(args)
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            res = await share_report(db, user, batch_id=batch_id, session_id=self.session_id)
            return {"ok": bool(res.get("ok")), "summary": res.get("summary") or "", "data": res}

    # ── 098 设置域 handlers（仅 admin；写工具预演/落库）────────────
    @asynccontextmanager
    async def _settings_admin_session(self):
        from app.services.access import require_project_admin

        async with self._asset_session() as (db, user):
            if user is None:
                raise HTTPException(status_code=401, detail="会话用户不存在")
            await require_project_admin(user)
            yield db, user

    async def _settings_overview(self, args: dict) -> dict:
        from app.services.harness_settings import settings_overview

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法查看设置"}
        async with self._settings_admin_session() as (db, user):
            data = await settings_overview(db, user, project_id=(args or {}).get("project_id"))
        return {
            "ok": True,
            "summary": (
                f"设置总览：模型 {'已配置' if data['ai']['configured'] else '未配置完整'}，"
                f"Profile {len(data['profiles'])} 个，Worker 在线 {data['workers']['online']}/{data['workers']['total']}，"
                f"最近变更 {len(data['recent_changes'])} 条"
            ),
            "data": data,
        }

    async def _settings_check(self, args: dict) -> dict:
        from app.services.harness_settings import check_settings

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法执行系统体检"}
        args = args or {}
        use_llm = bool(args.get("use_llm"))
        async with self._settings_admin_session() as (db, user):
            data = await check_settings(db, user, project_id=args.get("project_id"), use_llm=use_llm)
        return {
            "ok": True,
            "summary": data["summary"],
            "data": data,
        }

    async def _prepare_platform_settings_update_ai(self, args: dict) -> dict:
        from app.services.harness_settings import preview_ai_update

        args = args or {}
        patch = {k: v for k, v in args.items() if k in {"model", "api_base", "temperature", "max_context_tokens", "enable_thinking", "api_key"} and v is not None}
        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法更新 AI 配置"}
        async with self._settings_admin_session() as (db, user):
            data = await preview_ai_update(db, user, patch=patch)
        changed = data.get("changed") or []
        return {
            "ok": True,
            "summary": "将更新 AI 配置：" + ("、".join(changed) if changed else "无变化（待审批）"),
            "data": {
                "before": data["before"],
                "after": data["after"],
                "changes": [
                    {"field": k, "before": data["before"].get(k), "after": data["after"].get(k)}
                    for k in changed
                ],
                "preview": {"changes": [
                    {"field": k, "before": data["before"].get(k), "after": data["after"].get(k)}
                    for k in changed
                ]},
            },
        }

    async def _apply_platform_settings_update_ai(self, args: dict) -> dict:
        from app.services.harness_settings import update_ai_config

        args = args or {}
        patch = {k: v for k, v in args.items() if k in {"model", "api_base", "temperature", "max_context_tokens", "enable_thinking", "api_key"} and v is not None}
        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法更新 AI 配置"}
        async with self._settings_admin_session() as (db, user):
            data = await update_ai_config(db, user, patch=patch, session_id=self.session_id)
        changed = data.get("changed") or []
        return {
            "ok": True,
            "summary": "已更新 AI 配置：" + ("、".join(changed) if changed else "无变化"),
            "data": {"before": data["before"], "after": data["after"], "changed": changed},
        }

    async def _platform_profile_list(self, args: dict) -> dict:
        from app.services.harness_settings import list_profiles_admin

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法查看 Profile"}
        async with self._settings_admin_session() as (db, user):
            data = await list_profiles_admin(db, user)
        return {
            "ok": True,
            "summary": f"共 {len(data['items'])} 个 Agent Profile：" + "、".join(str(p.get("name")) for p in data["items"]),
            "data": data,
        }

    async def _prepare_platform_profile_update(self, args: dict) -> dict:
        from app.services.harness_settings import preview_profile_update

        args = args or {}
        if args.get("profile_id") in (None, ""):
            return {"ok": False, "summary": "profile_id 不能为空"}
        allowed = {"display_name", "description", "system_prompt", "tool_allowlist", "approval_tools", "max_turns", "max_tool_calls", "timeout_s"}
        patch = {k: v for k, v in args.items() if k in allowed and v is not None}
        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法更新 Profile"}
        async with self._settings_admin_session() as (db, user):
            data = await preview_profile_update(db, user, args.get("profile_id"), patch=patch)
        changed = data.get("changed") or []
        return {
            "ok": True,
            "summary": "将更新 Profile：" + ("、".join(changed) if changed else "无变化（待审批）"),
            "data": {
                "before": data["before"],
                "after": data["after"],
                "changes": [{"field": k, "before": data["before"].get(k), "after": data["after"].get(k)} for k in changed],
                "preview": {"changes": [{"field": k, "before": data["before"].get(k), "after": data["after"].get(k)} for k in changed]},
            },
        }

    async def _apply_platform_profile_update(self, args: dict) -> dict:
        from app.services.harness_settings import update_profile

        args = args or {}
        if args.get("profile_id") in (None, ""):
            return {"ok": False, "summary": "profile_id 不能为空"}
        allowed = {"display_name", "description", "system_prompt", "tool_allowlist", "approval_tools", "max_turns", "max_tool_calls", "timeout_s"}
        patch = {k: v for k, v in args.items() if k in allowed and v is not None}
        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法更新 Profile"}
        async with self._settings_admin_session() as (db, user):
            data = await update_profile(db, user, args.get("profile_id"), patch=patch, session_id=self.session_id)
        changed = data.get("changed") or []
        return {
            "ok": True,
            "summary": f"已更新 Profile「{data['profile'].get('name')}」：" + ("、".join(changed) if changed else "无变化"),
            "data": {"before": data["before"], "after": data["after"], "changed": changed, "profile": data["profile"]},
        }

    async def _platform_model_test(self, args: dict) -> dict:
        from app.services.harness_settings import test_model

        args = args or {}
        patch = {k: v for k, v in args.items() if k in {"model", "api_base", "api_key", "prompt"} and v is not None}
        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法测试模型"}
        async with self._settings_admin_session() as (db, user):
            data = await test_model(db, user, patch=patch)
        if data.get("ok"):
            summary = f"模型连接测试成功（{data.get('latency_ms', 0)}ms）"
            if data.get("reply_preview"):
                summary += f"：{str(data['reply_preview'])[:80]}"
        else:
            summary = f"模型连接测试失败：{data.get('error') or '未知错误'}"
        return {"ok": bool(data.get("ok")), "summary": summary, "data": data}

    async def _platform_worker_status(self, args: dict) -> dict:
        from app.services.harness_settings import worker_status

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法查看 Worker 状态"}
        async with self._settings_admin_session() as (db, user):
            data = await worker_status(db, user)
        workers = data.get("workers") or {}
        queue = data.get("queue") or {}
        agents = data.get("agents") or {}
        return {
            "ok": True,
            "summary": (
                f"Worker 在线 {workers.get('online', 0)}/{workers.get('total', 0)}；"
                f"队列排队 {queue.get('queued', 0)} / 运行 {queue.get('running', 0)}；"
                f"客户端节点在线 {agents.get('online', 0)}/{agents.get('total', 0)}"
            ),
            "data": data,
        }

    # ── 098 知识域 handlers ─────────────────────────────────
    async def _knowledge_add_impl(self, args: dict, *, dry_run: bool) -> dict:
        from app.services.harness_changes import record_change
        from app.services.harness_knowledge import CONTENT_MAX, create_knowledge

        if not self.user_id:
            return {"ok": False, "summary": "会话缺少用户，无法写入知识"}
        args = args or {}
        project_id = self._asset_project_id(args, self.project_id)
        title = str(args.get("title") or "").strip()
        content = str(args.get("content") or "").strip()
        if not content:
            return {"ok": False, "summary": "知识内容 content 不能为空"}
        if len(content) > CONTENT_MAX:
            return {"ok": False, "summary": f"知识内容过长（上限 {CONTENT_MAX} 字符）"}
        title = title or content[:40]
        raw_tags = args.get("tags")
        if isinstance(raw_tags, list):
            tags = ",".join(str(t).strip() for t in raw_tags if str(t).strip())[:200]
        else:
            tags = str(raw_tags or "").strip()[:200]
        source_case_id = args.get("source_case_id")
        after = {
            "project_id": project_id, "title": title[:200], "content_preview": content[:160],
            "tags": tags, "source_session_id": str(args.get("source_session_id") or self.session_id or ""),
            "source_case_id": source_case_id,
        }
        async with self._asset_session() as (db, user):
            if user is None:
                return {"ok": False, "summary": "会话用户不存在"}
            from app.services.access import ensure_project_access_optional

            ensure_project_access_optional(user, project_id)
            if dry_run:
                return {
                    "ok": True,
                    "summary": f"将写入知识「{title[:40]}」" + (f"（项目 {project_id}）" if project_id is not None else "（全局）"),
                    "data": {
                        "before": None, "after": after,
                        "changes": [{"field": "knowledge", "before": None, "after": title[:80]}],
                        "preview": {"changes": [{"field": "knowledge", "before": None, "after": title[:80]}]},
                    },
                }
            try:
                saved = await create_knowledge(
                    db, user, project_id=project_id, title=title, content=content, tags=tags,
                    source_session_id=str(args.get("source_session_id") or self.session_id or "") or None,
                )
                await record_change(
                    db, project_id=project_id, entity_type="knowledge", entity_id=str(saved.get("id")),
                    action="create", session_id=self.session_id,
                    summary=f"新增知识「{saved.get('title')}」", before=None, after=saved,
                    user_id=getattr(user, "id", None),
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return {
            "ok": True,
            "summary": f"已写入知识「{saved.get('title')}」",
            "data": {"before": None, "after": saved, "knowledge": saved},
        }

    async def _prepare_knowledge_add(self, args: dict) -> dict:
        return await self._knowledge_add_impl(args or {}, dry_run=True)

    async def _apply_knowledge_add(self, args: dict) -> dict:
        return await self._knowledge_add_impl(args or {}, dry_run=False)

    async def prepare_write(self, name: str, args: dict | None = None) -> dict:
        """写工具预演：不得写库；返回 ok/summary/data（含 before/after/changes）。"""
        handler = getattr(self, f"_prepare_{name}", None)
        if handler is None:
            return {"ok": False, "summary": f"写工具 {name} 尚未实现"}
        return await self._run_native(name, handler, args, measure=False)

    async def apply_write(self, name: str, args: dict | None = None) -> dict:
        """审批通过后执行写工具：落库、写 harness_changes 与审计。"""
        handler = getattr(self, f"_apply_{name}", None)
        if handler is None:
            return {"ok": False, "summary": f"写工具 {name} 尚未实现"}
        return await self._run_native(name, handler, args, measure=True)

    async def approval_preview(self, name: str, args: dict | None = None) -> dict:
        """审批前预演：返回 risk/before/after/preview，供 approval_required 事件展示。"""
        risk = risk_of(name)
        if risk == "read":
            # 兼容旧 approval_tools（历史上只有 read 级别工具被加入审批列表）
            return {
                "ok": True,
                "summary": f"调用工具 {name}",
                "risk": "approval",
                "preview": {"tool": name},
            }
        prep = await self.prepare_write(name, args)
        data = prep.get("data") if isinstance(prep.get("data"), dict) else {}
        extra_preview = data.get("preview") if isinstance(data.get("preview"), dict) else {}
        approval_changes = data.get("changes")
        if not isinstance(approval_changes, list):
            approval_changes = extra_preview.get("changes") if isinstance(extra_preview.get("changes"), list) else []
        out: dict[str, Any] = {
            "ok": bool(prep.get("ok")),
            "summary": str(prep.get("summary") or ""),
            "risk": risk,
            "preview": {**extra_preview, "tool": name, "changes": approval_changes},
        }
        if "before" in data:
            out["before"] = data.get("before")
        if "after" in data:
            out["after"] = data.get("after")
        return out

    async def execute_approved(self, name: str, args: dict | None = None) -> dict:
        """审批通过后的执行入口：写工具走 apply_write，读工具走普通 execute。"""
        if risk_of(name) != "read":
            return await self.apply_write(name, args)
        return await self.execute(name, args)  # type: ignore[attr-defined]
