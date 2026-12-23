# 096 Harness-first 工作台（P0）

> 目标：把 VoyanTest 从「传统测试管理 Web」升级为 **Harness 类型软件**——以任务目标为入口，
> 由大模型驱动真实浏览器与平台工具完成测试工作，并沉淀可交付的证据与报告。
> 本 P0 复用 092/093 的 Agent Harness 内核与 095 的 Electron 桌面底座；Docker Web 与桌面客户端共用同一套后端/前端。

## 1. 入口与布局

- 入口：`/harness`（登录成功默认跳转；`/` 重定向 `/harness`）。
- 全屏三栏：
  1. **任务历史**（深色侧栏）：新建测试任务、会话列表（状态点、轮次/工具数、时间）、后端连接状态、项目切换、停止任务、返回经典版。
  2. **工作区**（中间）：标题 + 状态胶囊 + 审批横幅 + 时间线 + 结束卡片 + 输入框（运行中可插话/停止）。
  3. **证据与产物**（右侧）：截图缩略图（大图预览）、`report.md` 内联预览/下载。
- 侧栏「工作台」菜单项与 `system settings` 入口保留；旧导航页面（项目/用例/报告等）仍可返回使用。

![首页](screenshots/096/01-home.png)

## 2. 任务类型与角色

- 内置三个模板：**登录流程测试**、**平台用例回归**、**失败诊断**；也可自由输入目标。
- `test-engineer` 角色（096 新增）：系统提示要求「理解目标 → 计划 → 真实浏览器验证 → 必要时执行平台用例
  → 记录证据 → 输出可交付结论」；允许 `browser_*` + `platform_*` 工具；`platform_run_case` 需人工审批。
- 其它内置角色：`ui-executor`、`ui-healer`（保持原行为）。

## 3. 执行链路

```
用户目标 → AgentLoop（ContextBuilder + ModelGateway）
   ├─ browser_goto / snapshot / click / fill / press / wait / screenshot  → Playwright MCP（真实浏览器）
   ├─ platform_get_case / list_cases / list_environments / run_case / batch_status / get_run_report
   │       └─ platform_run_case → 审批（批准/拒绝）→ 平台批次执行 → 结果回传
   └─ finish → 结束卡片 + 自动生成 report.md
```

- **API 用例步骤**：`platform_get_case` 对 `case_kind=api` 读取 `api_spec.steps`（方法/URL/断言摘要），
  避免 Agent 误判「0 步」而跳过校验。
- **审批**：后端落库 `harness_approvals` 并同步文件审批存储（跨进程等待方轮询），修复了此前对同步
  `decide_file_approval` 误用 `await` 导致的「同步文件审批失败」告警。
- **模型韧性**：连接错误/超时（无 HTTP status）、429、5xx 最多重试 2 次（1s、2s 退避）；400/422 不重试。
  真机会话中曾出现一次 `Connection error.`，自动重试后任务成功完成。
- **产物**：会话结束时由 `runner._generate_report_artifact()` 生成 `report.md`（目标、执行轨迹、证据、结论）；
  截图归档到 `data/agent_harness/<session>/`，并清理引擎工作目录中的源截图，避免污染仓库根目录。

## 4. 真机验收

环境：本机 PostgreSQL `127.0.0.1:15435/uitest`；本地引擎 `http://127.0.0.1:8003`（同版本代码）；
浏览器：Playwright MCP（Chrome）；登录 `admin / Admin@2024`。

| 场景 | 会话 | 结果 |
|---|---|---|
| 登录流程测试 | `bad431ec91434b559e57008e214829e6` | `completed`，10 轮 / 10 工具；产物 `report.md` + `login-flow.png` |
| 平台用例回归（805，环境 55） | `8865f5b4e3a34080b33fe1146da1acbc` | `completed`，11 轮 / 11 工具；`platform_run_case` 审批后执行，批次 **853** `passed 1/1`（run 1306）；产物 `report.md` + `env55_health_after_case805.png` + `env59_health_check.png` |

- 登录流程任务：`browser_goto → fill 用户名/密码 → click 登录 → snapshot 确认落地 → screenshot → finish`。
- 平台用例任务：`platform_get_case(805)` 返回「1 步：GET {{base_url}}/health，期望 200/ok」→
  `platform_list_environments` 确认环境 55 → `platform_run_case` 进入 `waiting_approval` →
  界面「批准执行」后台批次 853 通过 → `platform_batch_status` → 截图 → `finish`。
- 审批界面：`platform_run_case` 参数（case_id / environment_id）与「批准执行 / 拒绝 / 停止任务」按钮。
- 报告预览：`report.md` 内联 Markdown 渲染（标题/列表/加粗）。
- 截图见 `docs/screenshots/096/`：
  - `01-home.png` 工作台首页
  - `02-browser-task-finish.png` 登录流程任务结束卡片与证据
  - `03-approval.png` 平台用例执行审批
  - `04-platform-task-finish.png` 平台用例任务结束卡片
  - `05-report-preview.png` 报告预览

![审批](screenshots/096/03-approval.png)
![任务完成](screenshots/096/04-platform-task-finish.png)

## 5. 部署形态

两种形态共用同一套后端与前端（同一个 `/harness` 页面）：

- **Docker Web（`voyantest:096-harness`）**：`voyantest`（8002）+ `voyantest-worker-1` 两个容器；
  登录后默认进入 `/harness`，工作台通过浏览器与 vn 平台工具执行。截图 `docs/screenshots/096/06-docker-home.png`。
- **桌面客户端（Electron 096 版）**：`desktop/scripts/package-linux.sh` 打包 096 前端与本地引擎，
  首次启动连接 PostgreSQL 后本地执行；`/harness` 作为默认首页（登录重定向在两种形态均生效）。

```bash
# Docker 部署（096 镜像）
docker build -t voyantest:096-harness /tmp/096-build
# 重建 voyantest / voyantest-worker-1，保留 voyantest-data/reports/logs 卷与 SESSION_SECRET_KEY
curl -s http://127.0.0.1:8002/health   # {"status":"ok",...}
```

![Docker 工作台](screenshots/096/06-docker-home.png)

桌面 096 打包：`desktop/scripts/package-linux.sh` 输出 `VoyanTest-linux-x64`（1.1G）与 tar.gz（388M，sha256 `9e8856193b1788890b05ddfe0fcc0aa5769b94eb2089d03434395dbfb6b332d2`），
交付于 `/vol1/1000/tools/voyantest/096-harness/`。本机实测打包客户端启动本地引擎（随机端口）→ 登录 → 跳转 `/harness`，
页面含「工作台 / 新建测试任务 / 任务历史」；无头 Weston 下 CDP 截图偶发超时，视觉验收见 Docker 与源码壳截图。

## 6. 变更文件

后端：

- `core/agent_harness/config.py`：`TEST_ENGINEER_PROMPT`、`test-engineer` 内置 profile。
- `core/agent_harness/llm.py`：`ModelGateway.chat` 重试包装（`_create`）。
- `core/agent_harness/tools.py`：`case_steps_for_agent()`（api_spec 步骤展开）、截图归档清理。
- `core/agent_harness/runner.py`：`report_root()`、`_generate_report_artifact()`。
- `core/playwright_manager.py`：`_resolve_chrome_exe()` 系统 Chrome 回退。
- `app/services/agent_harness.py`：`decide_approval` 同步文件审批修复。
- `app/routers/agent_harness_router.py`：产物 `?inline=1` 内联下载。

前端：

- `frontend/src/pages/harness/index.tsx` + `index.module.less`（新增工作台）。
- `frontend/src/main.tsx`、`routes.ts`、`layout-utils.tsx`、`locale/index.ts`、`pages/login/form.tsx`。

测试：`tests/unit/test_harness_096.py`（4 条：API 步骤展开、UI 步骤保留、模型重试、文件审批往返）。

## 7. 已知限制（P0）

- 多 Agent 协作/队列、知识库与学习闭环属 P1；报告 PDF/分享链接、移动端适配属 P2。
- 工作台以单任务执行为主；历史任务通过侧栏切换；停止任务为协作式取消（当前工具调用完成后生效）。
- 平台用例审批目前仅 `platform_run_case`；`platform_update_element` 等写操作在 `ui-healer` 角色中仍需审批。
- Docker 与桌面客户端分别使用各自的本机回环地址（`127.0.0.1:8002` / 本地引擎端口）；环境 `base_url` 需与执行端匹配。
- 无头环境（headless Weston）下 Electron 壳的 CDP 截图偶发超时属 095 已知问题，与本工作台无关。

## 8. 验证命令

```bash
cd /home/lzl/git-repos/uitest-work
venv/bin/python -m pytest tests/unit/test_harness_096.py -q     # 4 passed
venv/bin/python -m pytest tests/unit -q                          # 2394 passed
cd frontend && npx tsc --noEmit && npm run build
```
