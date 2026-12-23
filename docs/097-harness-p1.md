# 097 Harness P1 — 多 Agent 协作、会话固化与知识闭环

> 096 把 VoyanTest 升级为「Harness-first」单任务工作台；097 在其上补齐 P1：
> **协作团队**（规划→并行执行→审阅）、**会话固化回放**（不调 LLM 的确定性用例）、**知识库**（经验沉淀与注入）、**报告 PDF / 只读分享 / 移动端**。
> 仍为同一套后端/前端：Docker Web (`http://127.0.0.1:8002/harness`) 与 Electron 桌面客户端共用。

## 1. 交付内容

### 1.1 多 Agent 协作（`/harness` → 协作任务）

- 输入一个测试目标，规划 Agent 拆成 2–4 个可独立执行的子任务（规划失败自动降级为单任务），按 `max_parallel`（1–4，默认 2）在任务队列中并行执行。
- 子任务各自是标准 `harness_sessions`（独立上下文/审批/事件/截图产物），完成后由审阅 Agent 交叉复核，输出 `reviewer_verdict = approve | needs_review | reject` 与结论摘要。
- 任务状态：`queued → planning → running → reviewing → completed / failed / cancelled`；可取消（拒绝排队/运行中子任务待审批，保留已完成结果）；worker 启动时恢复未完成的团队。
- 真实模型下验证：3 个子任务并行（7/13/15 轮），审阅 3 轮 1 次工具调用，结论 `approve`，摘要「评审结论：通过。…」；团队结论自动进入知识库。

![协作任务完成](screenshots/097/097-team-v3-completed.png)

### 1.2 会话固化 + 确定性回放

- 会话详情操作条新增「固化为用例」：从事件中提取 `browser_goto/click/fill/press/wait` 与快照断言（`assert_text/assert_visible`），把 `[ref=e57]` 解析为 role/name 或 CSS/text 定位，生成项目内 `case_kind=functional` 用例 + 步骤；`compiled_script_meta.harness_replay` 保存回放规格；重复固化幂等（返回原用例）。
- 批次执行时优先检测 `harness_replay`，走 `core/agent_harness/replay.py`（Playwright，确定性）执行并逐步记录日志/截图/断言；**不调用 LLM**，失败会给出步骤与原因。
- 验证：会话 `4e4a…` 固化用例 `#806`（4 步、2 断言）；批次 `#854` 回放 `passed`，报告 `mode=harness_replay`、`summary=固化回放通过：4 步操作，2 项断言（8.1s，不调用 LLM）`。

### 1.3 知识库

- 表 `harness_knowledge`；`GET/POST/DELETE /api/harness/knowledge`（项目/关键词过滤、可编辑标签）。
- 会话/团队完成后自动沉淀一条（按 `source_session_id` / `source_team_id` 幂等）；团队沉淀为「团队结论：…」，普通会话沉淀为会话结论。
- 新会话的 `ContextBuilder` 自动注入同项目相关知识与 Agent 可用的 `knowledge_search` 工具；工作台「知识库」Tab 可查看/搜索/新增/删除（来源标签：会话沉淀/团队沉淀/人工）。

### 1.4 报告 PDF / 只读分享 / 移动端

- `GET /api/harness/sessions/{id}/report`、`/api/harness/teams/{id}/report` 返回只读报告 HTML；`?format=pdf` 使用 **ReportLab** 生成 A4 PDF（内嵌截图、约 8 页、镜像内可离线生成，不依赖 Chrome/打印服务）。
- 「只读分享」生成随机 token（会话/团队各一），`/api/harness/share/{token}` 与 `/pdf` 免登录访问；团队/会话详情可撤销分享（撤销后 404）；公开页不暴露内部事件 token 与审批详情。
- 分享页 390px 视口验证无横向溢出；工作台三 Tab 与报告在窄屏可用。

![团队报告](screenshots/097/097-team-report.png)

![分享页移动端](screenshots/097/097-share-mobile.png)

### 1.5 工作台 UI

- 左侧三 Tab：**测试任务 / 协作任务 / 知识库**；协作任务页含创建卡片、团队列表（状态/项目/时间/并行度）、子任务队列与结果摘要、审阅结论、团队事件时间线、查看报告/下载 PDF/只读分享/取消。
- 会话详情新增 **Harness P1 操作条**：查看报告 / PDF / 固化为用例 / 只读分享。

![协作任务列表](screenshots/097/097-teams-list.png)

## 2. 新增 API（均需登录，除非注明）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/harness/teams` | 创建协作任务（goal/title/project_id/max_parallel/auto_start） |
| GET | `/api/harness/teams` | 团队列表（project_id/status/limit） |
| GET | `/api/harness/teams/{id}` | 详情（子任务、团队事件、知识、报告路径） |
| POST | `/api/harness/teams/{id}/cancel` | 取消团队 |
| POST | `/api/harness/teams/{id}/share` | 生成/复用分享 token（返回 url/pdf_url） |
| DELETE | `/api/harness/teams/{id}/share` | 撤销分享 |
| GET | `/api/harness/teams/{id}/report` | 报告 HTML / `?format=pdf` |
| POST | `/api/harness/sessions/{id}/solidify` | 固化为可回放用例（幂等） |
| POST | `/api/harness/sessions/{id}/share` | 会话分享 token |
| DELETE | `/api/harness/sessions/{id}/share` | 撤销会话分享 |
| GET | `/api/harness/sessions/{id}/report` | 会话报告 HTML / `?format=pdf` |
| GET/POST/DELETE | `/api/harness/knowledge`（`/{id}`） | 知识库列表/新增/删除 |
| GET | `/api/harness/share/{token}`、`/pdf` | **免登录**只读报告与 PDF |

权限沿用 096：团队/会话/知识/固化按项目访问控制（admin 或项目成员/创建者）；知识按项目或创建者过滤；分享 token 只读且可撤销。

## 3. 关键实现

- 数据：`harness_teams`、`harness_team_tasks`、`harness_team_events`、`harness_knowledge`；`harness_sessions` 增 `team_id/team_role/task_seq/solidified_case_id/share_token/share_created_at`；DDL 在 `app/bootstrap/ddl.py` 幂等执行。
- 团队：`core/agent_harness/team.py`（`plan_tasks`、`run_team`、`_run_review`、`_extract_verdict`、`recover_teams`），`app/services/harness_teams.py`，`app/worker.py` 启动挂载（`QUEUE_CONSUMER_ENABLED=true`，由 worker 进程调度，避免 API 多 worker 重复跑）。
- 固化/回放：`app/services/harness_solidify.py`、`core/agent_harness/replay.py`、`core/runner/_orchestrator.py`（`run_test_case` 入口检测 `harness_replay`）。
- 报告/分享：`app/services/harness_report.py`（HTML 内嵌 base64 截图；ReportLab `reportlab==4.4.9` + `pypdf==6.10.2`）。
- 工具参数：`core/agent_harness/llm.py::parse_tool_arguments` 兼容二次编码 JSON、带真实换行的宽松 JSON、坏 JSON 的 finish 兜底；`loop.py` 在 `finish.summary` 为空时用最后助手正文兜底；审阅摘要补「评审结论：…」；`PLAN_SYSTEM` 不拆复核/写文件类子任务；`test-engineer` `max_turns=36`。

## 4. 真机验收记录（2026-12-23，uitest / 项目 47）

| 项 | 结果 |
|---|---|
| 团队 v1（4 任务） | 2 完成 2 失败（模型 finish 漏 summary、max_turns=26、规划含复核任务）；审阅 `needs_review`；暴露并修复 3 个问题 |
| 团队 v2（3 任务） | 3 子任务全部 `completed`，并行执行，审阅 `approve`，知识沉淀成功；报告 HTML/PDF 200 |
| 团队 v3（3 任务，修复后） | 子任务 7/13/15 轮；审阅 **3 轮 1 次工具调用**，`approve`；摘要「评审结论：通过。…」；知识库 3 条团队沉淀 |
| 固化回放 | 用例 `#806`：4 步 2 断言；批次 `#854` `passed`；`mode=harness_replay`，8.1s，不调 LLM |
| PDF | 团队报告 PDF 200，8 页 1.76MB（`%PDF-1.4`）；会话报告 PDF 200 |
| 分享 | 团队/会话 HTML、PDF 免登录 200；`390px` 时 `scrollWidth=390` 无溢出 |
| 回归 | 单测 `tests/unit/test_harness_p1.py` 9 passed；相关契约通过；`npm run build` 通过 |
| 部署 | 镜像 `voyantest:097-harness`（基于单层 `voyantest:096-flat`）；`voyantest` + `voyantest-worker-1` 健康；DB `uitest`（postgres 172.17.0.1:15435） |
| 桌面客户端 | 097 发布包 `VoyanTest-linux-x64`（Electron + 本地引擎）；headless Weston 启动后连接本地引擎（随机端口 41511），登录进入 `/harness`，三 Tab（测试任务/协作任务/知识库）与团队历史可见（截图 `097-desktop-harness.png`） |

## 5. 使用方式

1. 浏览器打开 `http://127.0.0.1:8002/harness`（admin / 初始密码见部署说明），项目选 `046-UI-verify`。
2. 单任务：在「测试任务」输入目标 → 执行；完成后在会话详情点「固化为用例」「只读分享」或「PDF」。
3. 协作：切到「协作任务」→ 输入目标（可含 URL/账号）→ 选并行度 → 开始协作；完成后查看审阅结论、子任务结果、报告；可取消/分享。
4. 知识：切到「知识库」查看/搜索/新增/删除；团队和会话完成后会自动沉淀。
5. 分享：`/api/harness/share/<token>` 手机浏览器直接打开；团队详情可撤销分享。

## 6. 已知限制

- 协作调度在 worker 进程内（`max_parallel` 并发信号量），非跨机分布式队列；worker 重启会恢复排队/运行中的团队（重新排队）。
- 审阅 Agent 默认不重复执行子任务，但遇到子任务互相矛盾时可用少量工具补充验证（最多约 3 次）；仍消耗 LLM token。
- 固化回放覆盖 `goto/click/fill/press/wait` 与 `assert_text/assert_visible`；复杂交互（拖拽、文件上传、iframe、hover、多标签）不会固化，需回退到 Harness 或脚本用例。
- PDF 用 ReportLab 生成（非 Chromium 打印），样式为服务端报告模板；与 HTML 页面不是逐像素一致。
- 分享 token 为无口令只读链接；撤销后立即 404，但已缓存/截图内容无法回收。

## 7. 截图

- `docs/screenshots/097/097-teams-list.png`：协作任务页（团队列表、队列、审阅结论）
- `docs/screenshots/097/097-team-v3-completed.png`：v3 完成态
- `docs/screenshots/097/097-team-report.png`：团队报告 HTML
- `docs/screenshots/097/097-share-mobile.png`：390px 分享页
- `docs/screenshots/097/097-desktop-harness.png`：097 桌面客户端 `/harness` 工作台（三 Tab）
- `docs/screenshots/097/097-teams-empty.png`、`097-team-running.png`：首轮团队空态/运行态
