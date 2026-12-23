# 096 实现计划

## 技术上下文

- 后端：FastAPI + SQLAlchemy async + PostgreSQL；Agent Harness 内核在 `core/agent_harness/`
  （loop / llm / tools / runner / approval / policy / context / config），服务层
  `app/services/agent_harness.py`，路由 `app/routers/agent_harness_router.py`。
- 浏览器工具：Playwright MCP（`@playwright/mcp`），`core/playwright_manager.py` 管理子进程；
  无自带 Chromium 时回退系统 Chrome/Chromium（桌面客户端/测试机必需）。
- 前端：React 17 + Arco Design + React Router v5 + axios；新页面 `frontend/src/pages/harness/`
  （`index.tsx` + `index.module.less`），全屏覆盖布局；`main.tsx` 增加 `/harness` 路由。

## 改动清单

1. `core/agent_harness/config.py`：新增 `TEST_ENGINEER_PROMPT` 与 `test-engineer` 内置 profile
   （allowlist/approval_tools/max_turns=26/max_tool_calls=80/timeout=1200）。
2. `core/agent_harness/llm.py`：`ModelGateway.chat` 内增加 `_create` 重试包装（连接错误/429/5xx
   最多 2 次，1s/2s 退避；400/422 仍走 JSON 降级）。
3. `core/agent_harness/tools.py`：
   - 抽出 `case_steps_for_agent(case)`：关系表 UI 步骤 + `api_spec.steps` 展开；
   - `_browser_screenshot` 归档后清理工作目录源文件；
   - 截图/产物返回路径。
4. `core/agent_harness/runner.py`：会话结束时 `_generate_report_artifact()` 生成 `report.md`
   （目标、轨迹、证据、结论），通过 `add_artifact(kind="report")` 入库；`report_root()` 可用
   `VOYANTEST_REPORT_DIR` 覆盖，默认 `data/agent_harness`。
5. `core/playwright_manager.py`：抽出 `_resolve_chrome_exe()`，优先 Playwright 自带 Chromium，
   回退 `VOYANTEST_BROWSER_EXECUTABLE` / 系统 Chrome/Chromium/Edge。
6. `app/services/agent_harness.py`：修复 `decide_approval` 同步调用（`decide_file_approval` 是同步函数，
   不能 `await`），消除「同步文件审批失败」告警。
7. `app/routers/agent_harness_router.py`：`GET /api/agent/sessions/{id}/artifacts/{aid}/file?inline=1`
   支持内联预览。
8. 前端：
   - `pages/harness/index.tsx`：三栏工作台（任务历史 / 时间线 / 证据）、模板、审批、SSE、报告预览、停止；
   - `pages/harness/index.module.less`：完整样式（170+ class，响应式）；
   - `main.tsx` / `routes.ts` / `layout-utils.tsx` / `locale/index.ts` / `pages/login/form.tsx`：
     `/harness` 路由、`/` 与登录后跳转、菜单入口、图标与双语。
9. 测试：`tests/unit/test_harness_096.py`（API 步骤展开、UI 步骤、模型重试、文件审批往返）。
10. 文档：`docs/096-harness工作台.md`、本目录 spec/plan/tasks；截图 `docs/screenshots/096/`。

## 验证

- 真机 A（浏览器任务）：`http://127.0.0.1:8003/harness` 会话 `bad431ec…`（10 轮/10 工具）→
  completed，产物 `report.md` + `login-flow.png`。
- 真机 B（平台用例）：会话 `8865f5b4…`：`platform_get_case(805)` 返回 1 步；`platform_run_case`
  进入 `waiting_approval`；UI 批准后批次 853 `passed 1/1`；模型出现一次 Connection error 后
  自动重试成功；最终 completed 11 轮/11 工具。
- 单测：`tests/unit/test_harness_096.py` 4 passed；`tests/unit` 全量通过。
- 构建：`npx tsc --noEmit`、`npm run build`；镜像 `voyantest:096-harness` 部署 8002 + worker；
  桌面客户端 096 打包（复用 095 Electron 壳）。
