"""092 Agent Harness ToolBus。

P0 工具（FR-004）：
- browser.goto/snapshot/click/fill/press/wait/screenshot
- platform.list_cases/get_case/run_case/batch_status/get_run_report
- platform.list_elements/heal_element/update_element
- finish

所有工具返回统一结构：{"ok": bool, "summary": str, "data": ...}
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from core.agent_harness.native_tools import NATIVE_TOOL_DEFINITIONS, NATIVE_TOOL_NAMES, NativeToolMixin
from core.agent_harness.tool_risks import risk_of

logger = logging.getLogger(__name__)

_MAX_SNAPSHOT_CHARS = 12000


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


TOOL_DEFINITIONS: list[dict] = [
    _fn("browser_goto", "在浏览器中打开 URL", {"url": {"type": "string", "description": "完整 URL"}}, ["url"]),
    _fn("browser_snapshot", "获取当前页面可访问性快照（含可点击 ref），操作后用它观察结果", {}),
    _fn(
        "browser_click",
        "点击元素。target 可以是快照 ref（如 e12）、CSS 选择器或 text=文本",
        {
            "target": {"type": "string"},
            "reason": {"type": "string", "description": "为什么点击，用于审批和排查"},
        },
        ["target"],
    ),
    _fn(
        "browser_fill",
        "在输入框中填写文本（会先清空）",
        {"target": {"type": "string"}, "value": {"type": "string"}},
        ["target", "value"],
    ),
    _fn("browser_press", "按下键盘按键，如 Enter、Escape、Control+A", {"key": {"type": "string"}}, ["key"]),
    _fn("browser_wait", "等待若干毫秒", {"ms": {"type": "integer", "minimum": 0, "maximum": 30000}}, ["ms"]),
    _fn("browser_screenshot", "截取当前页面截图，用于留证", {"name": {"type": "string"}}),
    _fn(
        "platform_list_cases",
        "列出项目下的测试用例",
        {
            "project_id": {"type": "integer"},
            "keyword": {"type": "string"},
            "case_kind": {"type": "string", "enum": ["functional", "ui", "api"]},
            "limit": {"type": "integer"},
        },
    ),
    _fn("platform_get_case", "读取一条用例的详情与步骤", {"case_id": {"type": "integer"}}, ["case_id"]),
    _fn(
        "platform_list_environments",
        "列出项目可用的测试环境（id、名称、base_url），执行用例前用它选择 environment_id",
        {"project_id": {"type": "integer"}},
    ),
    _fn(
        "platform_run_case",
        "在平台执行一条用例（走现有确定性批次执行），返回批次与运行结果。高风险，需要审批。",
        {
            "case_id": {"type": "integer"},
            "environment_id": {"type": "integer", "description": "可选环境 ID"},
            "timeout_s": {"type": "integer", "description": "最长等待秒数，10–900，默认 300"},
        },
        ["case_id"],
    ),
    _fn(
        "platform_batch_status",
        "查询批次状态与每条运行结果；wait_s>0 时轮询到批次结束或超时",
        {
            "batch_id": {"type": "integer"},
            "wait_s": {"type": "integer", "minimum": 0, "maximum": 300},
        },
        ["batch_id"],
    ),
    _fn(
        "platform_list_elements",
        "列出项目元素库元素（主定位与候选链）",
        {"project_id": {"type": "integer"}, "keyword": {"type": "string"}},
    ),
    _fn(
        "knowledge_search",
        "检索项目 Harness 知识库（历史测试结论、踩坑经验、环境/账号约定等）；开始任务或遇到相似问题时使用",
        {
            "query": {"type": "string", "description": "检索关键词，如 登录、验证码、环境地址"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 10},
        },
        ["query"],
    ),
    _fn(
        "platform_get_run_report",
        "读取一次失败运行的原因、步骤与报告摘要",
        {"run_id": {"type": "integer"}},
        ["run_id"],
    ),
    _fn(
        "platform_update_element",
        "把元素库元素的主定位更新为新定位（旧定位降级进候选链）。高风险，需要审批。",
        {
            "element_id": {"type": "integer"},
            "locator": {
                "type": "string",
                "description": "Python Playwright 表达式，例如 get_by_role(\"button\", name=\"保存\")",
            },
        },
        ["element_id", "locator"],
    ),
    _fn(
        "platform_heal_element",
        "修复元素库元素定位（与 platform_update_element 等价）。高风险，需要审批。",
        {
            "element_id": {"type": "integer"},
            "locator": {"type": "string", "description": "Python Playwright 表达式"},
        },
        ["element_id", "locator"],
    ),
    _fn(
        "finish",
        "结束本次会话；必须调用",
        {
            "status": {"type": "string", "enum": ["completed", "failed"]},
            "summary": {"type": "string", "description": "中文总结：完成了什么、结果/证据、后续建议"},
        },
        ["status", "summary"],
    ),
]

TOOL_DEFINITIONS.extend(NATIVE_TOOL_DEFINITIONS)

TOOL_NAMES = [t["function"]["name"] for t in TOOL_DEFINITIONS]


def tools_for_profile(profile) -> list[dict]:
    raw_allow = profile.get("tool_allowlist") if isinstance(profile, dict) else getattr(profile, "tool_allowlist", None)
    allow = list(raw_allow or [])
    if not allow:
        return list(TOOL_DEFINITIONS)
    return [t for t in TOOL_DEFINITIONS if t["function"]["name"] in allow]


def case_steps_for_agent(case) -> list[dict]:
    """把用例步骤转成 Agent 可读结构；接口用例（api）展开 api_spec.steps。

    UI/功能用例的步骤在关系表 steps；接口用例的步骤快照在 api_spec.steps。
    不统一展开会导致 Agent 误判「0 步」而跳过有效校验。
    """
    steps: list[dict] = []
    for step in sorted(getattr(case, "steps", []) or [], key=lambda s: getattr(s, "step_order", 0)):
        structured = getattr(step, "structured_step", None) or {}
        steps.append(
            {
                "order": getattr(step, "step_order", 0),
                "action": getattr(step, "action", None) or structured.get("action"),
                "target": getattr(step, "target", None) or structured.get("target_name"),
                "value": getattr(step, "value", None) or getattr(step, "expected_result", None),
                "expected": getattr(step, "expected_result", None),
                "selector": getattr(step, "selector", None) or structured.get("selector"),
                "locator": structured.get("playwright_locator"),
            }
        )
    api_spec = getattr(case, "api_spec", None) or {}
    api_steps = api_spec.get("steps") if isinstance(api_spec, dict) else None
    if (getattr(case, "case_kind", None) or "") == "api" and api_steps:
        steps = []
        for idx, step in enumerate(api_steps, start=1):
            if not isinstance(step, dict):
                continue
            request = step.get("request") or {}
            method = str(request.get("method") or "GET").upper()
            url = str(request.get("url") or request.get("path") or "")
            assertions = step.get("assertions") or []
            steps.append(
                {
                    "order": step.get("order") or idx,
                    "action": "api",
                    "target": f"{method} {url}",
                    "value": step.get("name") or "",
                    "expected": [
                        f"{a.get('name') or a.get('type')}: {a.get('condition') or 'equals'} {a.get('expected')}"
                        for a in assertions
                        if isinstance(a, dict) and a.get("enable", True)
                    ],
                    "name": step.get("name") or "",
                }
            )
    return steps


class ToolBus(NativeToolMixin):
    def __init__(
        self,
        mcp_manager,
        *,
        session_id: str,
        project_id: int | None = None,
        user_id: int | None = None,
        artifacts_dir: str | None = None,
    ):
        self.mcp = mcp_manager
        self.session_id = session_id
        self.project_id = project_id
        self.user_id = user_id
        self.artifacts_dir = Path(artifacts_dir or "data/agent_harness")
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)

    async def _project_allowed(self, project_id: int | None) -> bool:
        """校验会话用户是否有权访问该项目（admin 不受限）。"""
        from app.database import AsyncSessionLocal
        from app.db_models import User

        if not project_id:
            return False
        async with AsyncSessionLocal() as db:
            user = await db.get(User, self.user_id) if self.user_id else None
        if user is None:
            return False
        return (user.role or "") == "admin" or int(project_id) in (user.project_ids or [])

    # ── browser ─────────────────────────────────────────────
    async def _browser_goto(self, args: dict) -> dict:
        url = str(args.get("url") or "").strip()
        if not url:
            return {"ok": False, "summary": "url 为空"}
        if url.startswith("/"):
            base = await self._platform_base_url()
            if base:
                url = base.rstrip("/") + url
        result = await self.mcp.call_tool("browser_navigate", {"url": url})
        ok = bool(result.get("success", True))
        return {
            "ok": ok,
            "summary": f"已打开 {url}" if ok else f"打开失败: {self._content_text(result)[:200]}",
            "data": self._brief(result),
        }

    async def _browser_snapshot(self, _args: dict) -> dict:
        result = await self.mcp.call_tool("browser_snapshot", {})
        text = self._content_text(result)
        if len(text) > _MAX_SNAPSHOT_CHARS:
            text = text[:_MAX_SNAPSHOT_CHARS] + "...(快照截断)"
        url = ""
        try:
            info = await self.mcp.call_tool("browser_evaluate", {"function": "() => location.href"})
            url = self._content_text(info)[:300]
        except Exception:  # noqa: BLE001
            logger.debug("读取 URL 失败", exc_info=True)
        return {"ok": True, "summary": "页面快照", "data": {"url": url, "snapshot": text}}

    async def _browser_click(self, args: dict) -> dict:
        target = str(args.get("target") or "").strip()
        if not target:
            return {"ok": False, "summary": "target 为空"}
        result = await self.mcp.execute_tool_call(
            {"action": "click", "selector": target, "description": str(args.get("reason") or "")}
        )
        ok = bool(result.get("success", True)) and not result.get("error")
        return {"ok": ok, "summary": ("点击 " + target) if ok else f"点击失败: {result.get('error')}", "data": self._brief(result)}

    async def _browser_fill(self, args: dict) -> dict:
        target = str(args.get("target") or "").strip()
        value = str(args.get("value") or "")
        if not target:
            return {"ok": False, "summary": "target 为空"}
        result = await self.mcp.execute_tool_call({"action": "fill", "selector": target, "value": value})
        ok = bool(result.get("success", True)) and not result.get("error")
        return {"ok": ok, "summary": ("填写 " + target) if ok else f"填写失败: {result.get('error')}", "data": self._brief(result)}

    async def _browser_press(self, args: dict) -> dict:
        key = str(args.get("key") or "").strip()
        if not key:
            return {"ok": False, "summary": "key 为空"}
        result = await self.mcp.execute_tool_call({"action": "press_key", "value": key})
        ok = bool(result.get("success", True)) and not result.get("error")
        return {"ok": ok, "summary": f"按键 {key}" if ok else f"按键失败: {result.get('error')}", "data": self._brief(result)}

    async def _browser_wait(self, args: dict) -> dict:
        ms = max(0, min(int(args.get("ms") or 0), 30000))
        try:
            await self.mcp.call_tool("browser_wait_for", {"time": round(ms / 1000, 2)})
        except Exception:  # noqa: BLE001
            import asyncio

            await asyncio.sleep(ms / 1000)
        return {"ok": True, "summary": f"等待 {ms}ms"}

    async def _browser_screenshot(self, args: dict) -> dict:
        name = str(args.get("name") or "").strip().replace("\\", "/").split("/")[-1]
        if name in ("", ".", ".."):
            name = f"screenshot-{int(time.time())}.png"
        if not name.endswith(".png"):
            name += ".png"
        result = await self.mcp.call_tool("browser_take_screenshot", {"filename": name})
        ok = bool(result.get("success", True))
        path = self._collect_screenshot(name)
        return {
            "ok": ok,
            "summary": f"截图 {name}" if ok else f"截图失败: {self._content_text(result)[:200]}",
            "data": {"name": name, "path": str(path) if path else None, "result": self._brief(result)},
        }

    def _collect_screenshot(self, name: str) -> Path | None:
        """把 MCP 写出的截图归档到会话产物目录，返回归档后的绝对路径。"""
        import shutil

        target_dir = self.artifacts_dir / self.session_id
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / name
        if target.is_file():
            return target
        for base in (Path.cwd(), self.artifacts_dir, Path("/app"), Path("/tmp")):
            candidate = base / name
            if candidate.is_file():
                try:
                    shutil.copy2(candidate, target)
                    # MCP 把截图写在引擎工作目录时，归档后清理源文件，避免污染仓库根目录
                    if candidate.parent == Path.cwd() and candidate != target:
                        candidate.unlink(missing_ok=True)
                    return target
                except OSError:
                    logger.warning("截图归档失败: %s", candidate, exc_info=True)
        return None

    # ── platform ────────────────────────────────────────────
    async def _platform_base_url(self) -> str | None:
        if self.project_id is None:
            return None
        try:
            from app.database import AsyncSessionLocal
            from app.db_models import Project

            async with AsyncSessionLocal() as db:
                project = await db.get(Project, self.project_id)
                return getattr(project, "base_url", None) if project else None
        except Exception:  # noqa: BLE001
            return None

    async def _list_cases(self, args: dict) -> dict:
        from sqlalchemy import or_, select

        from app.database import AsyncSessionLocal
        from app.db_models import TestCase

        project_id = int(args.get("project_id") or self.project_id or 0)
        if not project_id:
            return {"ok": False, "summary": "缺少 project_id"}
        if not await self._project_allowed(project_id):
            return {"ok": False, "summary": f"无权访问项目 {project_id}"}
        keyword = str(args.get("keyword") or "").strip()
        case_kind = str(args.get("case_kind") or "").strip()
        limit = max(1, min(int(args.get("limit") or 20), 50))
        stmt = select(TestCase).where(TestCase.project_id == project_id)
        if case_kind:
            stmt = stmt.where(TestCase.case_kind == case_kind)
        if keyword:
            stmt = stmt.where(or_(TestCase.name.ilike(f"%{keyword}%"), TestCase.description.ilike(f"%{keyword}%")))
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(stmt.order_by(TestCase.id.desc()).limit(limit))).scalars().all()
            data = [
                {"id": c.id, "name": c.name, "case_kind": c.case_kind or "functional", "description": (c.description or "")[:200]}
                for c in rows
            ]
        return {"ok": True, "summary": f"找到 {len(data)} 条用例", "data": data}

    async def _list_environments(self, args: dict) -> dict:
        from sqlalchemy import select

        from app.database import AsyncSessionLocal
        from app.db_models import Environment

        project_id = int(args.get("project_id") or self.project_id or 0)
        if not project_id:
            return {"ok": False, "summary": "缺少 project_id"}
        if not await self._project_allowed(project_id):
            return {"ok": False, "summary": f"无权访问项目 {project_id}"}
        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    select(Environment).where(Environment.project_id == project_id).order_by(Environment.id)
                )
            ).scalars().all()
            data = [
                {
                    "id": e.id,
                    "name": e.name,
                    "base_url": e.base_url,
                    "browser": e.browser or "chromium",
                    "is_default": bool(e.is_default),
                }
                for e in rows
            ]
        return {"ok": True, "summary": f"找到 {len(data)} 个环境", "data": data}

    async def _get_case(self, args: dict) -> dict:
        from app.database import AsyncSessionLocal
        from app.db_models import TestCase

        case_id = int(args.get("case_id") or 0)
        if not case_id:
            return {"ok": False, "summary": "缺少 case_id"}
        async with AsyncSessionLocal() as db:
            case = await db.get(TestCase, case_id)
            if case is None:
                return {"ok": False, "summary": f"用例 {case_id} 不存在"}
            if not await self._project_allowed(case.project_id):
                return {"ok": False, "summary": f"无权访问项目 {case.project_id} 的用例"}
            steps = case_steps_for_agent(case)
            data = {
                "id": case.id,
                "name": case.name,
                "description": case.description,
                "case_kind": case.case_kind or "functional",
                "project_id": case.project_id,
                "steps": steps,
            }
        return {"ok": True, "summary": f"用例「{data['name']}」共 {len(steps)} 步", "data": data}

    async def _list_elements(self, args: dict) -> dict:
        from sqlalchemy import or_, select

        from app.database import AsyncSessionLocal
        from app.db_models import UiElement

        project_id = int(args.get("project_id") or self.project_id or 0)
        if not project_id:
            return {"ok": False, "summary": "缺少 project_id"}
        if not await self._project_allowed(project_id):
            return {"ok": False, "summary": f"无权访问项目 {project_id}"}
        keyword = str(args.get("keyword") or "").strip()
        stmt = select(UiElement).where(UiElement.project_id == project_id, UiElement.is_folder == False)  # noqa: E712
        if keyword:
            stmt = stmt.where(or_(UiElement.name.ilike(f"%{keyword}%"), UiElement.locator_value.ilike(f"%{keyword}%")))
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(stmt.order_by(UiElement.id.desc()).limit(50))).scalars().all()
            data = [
                {
                    "id": e.id,
                    "name": e.name,
                    "locator": e.locator_value,
                    "locator_type": e.locator_type,
                    "chain": e.locator_chain or [],
                }
                for e in rows
            ]
        return {"ok": True, "summary": f"找到 {len(data)} 个元素", "data": data}

    async def _get_run_report(self, args: dict) -> dict:
        import os

        from app.database import AsyncSessionLocal
        from app.db_models import RunBatch, TestCase, TestRun

        run_id = int(args.get("run_id") or 0)
        if not run_id:
            return {"ok": False, "summary": "缺少 run_id"}
        async with AsyncSessionLocal() as db:
            run = await db.get(TestRun, run_id)
            if run is None:
                return {"ok": False, "summary": f"运行 {run_id} 不存在"}
            case = await db.get(TestCase, run.case_id) if run.case_id else None
            batch = await db.get(RunBatch, run.batch_id) if run.batch_id else None
            _project_id = (case.project_id if case is not None else None) or (
                batch.project_id if batch is not None else None
            )
            if not await self._project_allowed(_project_id):
                return {"ok": False, "summary": f"运行 {run_id} 不存在"}
            case_name = (getattr(case, "name", None) if case else None) or getattr(run, "display_name", None) or "自定义请求"
            data = {
                "id": run.id,
                "case_id": run.case_id,
                "case_name": case_name,
                "status": run.status,
                "failure_kind": getattr(run, "failure_kind", None),
                "failure_reason": getattr(run, "failure_reason", None),
                "error_message": (getattr(run, "error_message", None) or "")[:2000],
                "duration": getattr(run, "duration", None),
                "started_at": str(getattr(run, "start_time", None)) if getattr(run, "start_time", None) else None,
                "finished_at": str(getattr(run, "end_time", None)) if getattr(run, "end_time", None) else None,
                "execution_mode": getattr(run, "execution_mode", None),
                "report_path": getattr(run, "report_path", None),
            }
            report_path = getattr(run, "report_path", None)
        report_steps = []
        if report_path:
            for candidate in (report_path, report_path + ".json"):
                if os.path.isfile(candidate):
                    try:
                        payload = json.loads(open(candidate, encoding="utf-8").read())
                        report_steps = payload.get("steps") or []
                        data["report_summary"] = {
                            "status": payload.get("status"),
                            "error": payload.get("error") or payload.get("error_message"),
                            "duration": payload.get("duration"),
                        }
                    except (OSError, json.JSONDecodeError):
                        pass
                    break
        data["steps"] = [
            {
                "order": s.get("step_order"),
                "success": s.get("success"),
                "error": s.get("error"),
                "action": (s.get("structured_step") or {}).get("action") or s.get("action"),
            }
            for s in report_steps[:30]
        ]
        return {"ok": True, "summary": f"运行 {run_id}（{case_name}）状态 {data['status']}", "data": data}

    async def _update_element(self, args: dict) -> dict:
        from app.database import AsyncSessionLocal
        from app.db_models import User
        from app.services.element_library import heal_element

        element_id = int(args.get("element_id") or 0)
        locator = str(args.get("locator") or "").strip()
        if not element_id or not locator:
            return {"ok": False, "summary": "缺少 element_id 或 locator"}
        async with AsyncSessionLocal() as db:
            user = await db.get(User, self.user_id) if self.user_id else None
            if user is None:
                return {"ok": False, "summary": "会话缺少用户，无法写回元素"}
            try:
                row = await heal_element(db, user, element_id, locator)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "summary": f"写回失败: {exc}"}
        return {
            "ok": True,
            "summary": f"元素 {element_id} 主定位已更新为 {row.get('locator_value')}",
            "data": {"id": row.get("id"), "locator": row.get("locator_value"), "chain": row.get("locator_chain")},
        }

    async def _heal_element(self, args: dict) -> dict:
        """FR-004 命名：platform_heal_element 与 platform_update_element 等价。"""
        return await self._update_element(args)

    async def _batch_snapshot(self, batch_id: int, limit: int = 20) -> dict | None:
        """读取批次与运行明细（供 run_case / batch_status 共用）。"""
        from sqlalchemy import select

        from app.database import AsyncSessionLocal
        from app.db_models import RunBatch, TestCase, TestRun

        async with AsyncSessionLocal() as db:
            batch = await db.get(RunBatch, batch_id)
            if batch is None:
                return None
            if not await self._project_allowed(batch.project_id):
                return None
            rows = (
                await db.execute(
                    select(TestRun).where(TestRun.batch_id == batch_id).order_by(TestRun.id).limit(limit)
                )
            ).scalars().all()
            runs = []
            for run in rows:
                case = await db.get(TestCase, run.case_id) if run.case_id else None
                runs.append(
                    {
                        "run_id": run.id,
                        "case_id": run.case_id,
                        "case_name": (getattr(case, "name", None) if case else None)
                        or getattr(run, "display_name", None)
                        or "自定义请求",
                        "status": run.status,
                        "failure_kind": getattr(run, "failure_kind", None),
                        "failure_reason": getattr(run, "failure_reason", None),
                        "duration": getattr(run, "duration", None),
                        "report_path": getattr(run, "report_path", None),
                    }
                )
            return {
                "batch_id": batch.id,
                "name": batch.name,
                "status": batch.status,
                "total_cases": batch.total_cases,
                "passed": batch.passed,
                "failed": batch.failed,
                "started_at": str(batch.started_at) if batch.started_at else None,
                "finished_at": str(batch.finished_at) if batch.finished_at else None,
                "runs": runs,
            }

    async def _batch_status(self, args: dict) -> dict:
        import asyncio

        batch_id = int(args.get("batch_id") or 0)
        if not batch_id:
            return {"ok": False, "summary": "缺少 batch_id"}
        wait_s = max(0, min(int(args.get("wait_s") or 0), 300))
        data = await self._batch_snapshot(batch_id)
        if data is None:
            return {"ok": False, "summary": f"批次 {batch_id} 不存在"}
        deadline = time.monotonic() + wait_s
        while data["status"] == "running" and time.monotonic() < deadline:
            await asyncio.sleep(2)
            data = await self._batch_snapshot(batch_id) or data
        return {
            "ok": True,
            "summary": (
                f"批次 {batch_id} 状态 {data['status']}"
                f"（通过 {data['passed']}/{data['total_cases']}，失败 {data['failed']}）"
            ),
            "data": data,
        }

    async def _run_case(self, args: dict) -> dict:
        """在平台执行一条用例：建批次 → 调现有确定性执行 → 回读运行结果。"""
        import asyncio

        from app import crud
        from app.database import AsyncSessionLocal
        from app.db_models import TestCase, User

        case_id = int(args.get("case_id") or 0)
        if not case_id:
            return {"ok": False, "summary": "缺少 case_id"}
        environment_id = args.get("environment_id")
        environment_id = int(environment_id) if environment_id else None
        timeout_s = max(10, min(int(args.get("timeout_s") or 300), 900))

        async with AsyncSessionLocal() as db:
            case = await db.get(TestCase, case_id)
            if case is None:
                return {"ok": False, "summary": f"用例 {case_id} 不存在"}
            project_id = int(case.project_id)
            case_name = case.name
            user = await db.get(User, self.user_id) if self.user_id else None
            if user is None:
                return {"ok": False, "summary": "会话缺少用户，无法执行用例"}
            if (user.role or "") != "admin" and project_id not in (user.project_ids or []):
                return {"ok": False, "summary": f"无权执行项目 {project_id} 的用例"}
            batch = await crud.create_run_batch(
                db,
                project_id,
                name=f"Agent {self.session_id[:8]} · {case_name}"[:200],
                total_cases=1,
                triggered_by=str(self.user_id),
                source="agent_harness",
            )
            batch_id = batch.id

        from core.runner._orchestrator import run_batch_test_cases

        timed_out = False
        error: str | None = None
        try:
            await asyncio.wait_for(
                run_batch_test_cases(
                    [case_id],
                    project_id,
                    batch_id=batch_id,
                    environment_id=environment_id,
                    triggered_by=str(self.user_id),
                    owner_id=self.user_id,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            timed_out = True
            logger.warning("Agent 执行用例超时 case=%s batch=%s timeout=%ss", case_id, batch_id, timeout_s)
        except Exception as exc:  # noqa: BLE001
            error = str(exc)
            logger.warning("Agent 执行用例失败 case=%s batch=%s", case_id, batch_id, exc_info=True)

        # 093：非超时的正常结束路径做批次收尾（超时则批次仍在跑，交给后台/轮询）
        if not timed_out:
            try:
                from app.services.batch_finalize import finalize_batch

                await finalize_batch(batch_id, self.user_id, max_wait_seconds=1)
            except Exception:  # noqa: BLE001
                logger.warning("Agent 批次收尾失败 batch=%s", batch_id, exc_info=True)

        data = await self._batch_snapshot(batch_id)
        if data is None:
            return {"ok": False, "summary": f"批次 {batch_id} 不存在"}
        if error:
            return {"ok": False, "summary": f"用例「{case_name}」执行异常: {error[:200]}", "data": data}
        if timed_out:
            return {
                "ok": True,
                "summary": (
                    f"用例「{case_name}」仍在执行（超过 {timeout_s}s），"
                    f"可用 platform_batch_status 轮询批次 {batch_id}"
                ),
                "data": data,
            }
        run = (data.get("runs") or [{}])[0]
        kind = run.get("failure_kind")
        return {
            "ok": True,
            "summary": f"用例「{case_name}」执行完成：{run.get('status')}" + (f"（{kind}）" if kind else ""),
            "data": data,
        }

    async def _finish(self, args: dict) -> dict:
        status = str(args.get("status") or "completed")
        summary = str(args.get("summary") or "")
        return {"ok": True, "summary": summary or "会话结束", "data": {"status": status, "summary": summary}, "finish": True}

    async def _knowledge_search(self, args: dict) -> dict:
        from app.database import AsyncSessionLocal
        from app.db_models import User
        from app.services.harness_knowledge import search_knowledge

        query = str(args.get("query") or "").strip()
        if not query:
            return {"ok": False, "summary": "query 不能为空"}
        try:
            limit = max(1, min(int(args.get("limit") or 5), 10))
        except (TypeError, ValueError):
            limit = 5
        async with AsyncSessionLocal() as db:
            user = await db.get(User, self.user_id) if self.user_id else None
            if user is None:
                return {"ok": False, "summary": "会话缺少用户，无法检索知识库"}
            rows = await search_knowledge(db, user, project_id=self.project_id, query=query, limit=limit)
        if not rows:
            return {"ok": True, "summary": f"未检索到与「{query}」相关的知识", "data": {"items": []}}
        data = [
            {
                "id": item.get("id"),
                "title": item.get("title"),
                "content": str(item.get("content") or "")[:1200],
                "tags": item.get("tags"),
            }
            for item in rows
        ]
        brief = "；".join(str(item.get("title") or "") for item in data)
        return {"ok": True, "summary": f"命中 {len(data)} 条知识：{brief[:200]}", "data": {"items": data}}

    # ── dispatch ────────────────────────────────────────────
    async def execute(self, name: str, args: dict | None = None) -> dict:
        args = args or {}
        started = time.monotonic()
        # 098：写工具的普通 execute 只返回预演，不得写库；审批通过后由
        # execute_approved() → apply_write() 真正执行。
        if risk_of(name) != "read":
            result = await self.prepare_write(name, args)
            result.setdefault("ok", False)
            result["preview_only"] = True
            result["duration_ms"] = int((time.monotonic() - started) * 1000)
            return result
        handler = getattr(self, f"_{name}", None)
        if handler is None and name.startswith("platform_"):
            # 平台工具对外名为 platform_xxx，内部处理器为 _xxx
            handler = getattr(self, f"_{name[len('platform_'):]}", None)
        if handler is None:
            if name in NATIVE_TOOL_NAMES:
                return {
                    "ok": False,
                    "summary": f"工具 {name} 尚未实现",
                    "duration_ms": int((time.monotonic() - started) * 1000),
                }
            return {
                "ok": False,
                "summary": f"未知工具: {name}",
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
        try:
            result = await handler(args)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Agent 工具执行异常: %s", name)
            result = {"ok": False, "summary": f"工具异常: {exc}"}
        result.setdefault("ok", False)
        result["duration_ms"] = int((time.monotonic() - started) * 1000)
        return result

    @staticmethod
    def _content_text(result: Any) -> str:
        if isinstance(result, dict):
            # PlaywrightMCPManager.call_tool 返回 {'success': bool, 'text': str}
            text = result.get("text")
            if isinstance(text, str) and text:
                return text
            content = result.get("content")
            if isinstance(content, list):
                parts = []
                for item in content:
                    if isinstance(item, dict):
                        parts.append(str(item.get("text") or item.get("content") or ""))
                    else:
                        parts.append(str(item))
                return "\n".join(p for p in parts if p)
            if content is not None:
                return str(content)
            return json.dumps({k: v for k, v in result.items() if k != "success"}, ensure_ascii=False, default=str)
        return str(result)

    @staticmethod
    def _brief(result: Any) -> Any:
        if isinstance(result, dict):
            brief = {k: v for k, v in result.items() if k != "content"}
            text = json.dumps(brief, ensure_ascii=False, default=str)
        else:
            text = result if isinstance(result, str) else str(result)
        return text[:1500]
